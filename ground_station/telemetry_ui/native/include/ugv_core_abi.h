#pragma once

#include <stdint.h>
#include <stddef.h>

#if defined(_WIN32)
  #define UGV_API __declspec(dllexport)
#else
  #define UGV_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* ---- Tag enums matching Python parser.py ---- */
enum UgvLogTag {
  UGV_TAG_BIN     = 0,
  UGV_TAG_ALERT   = 1,
  UGV_TAG_MISSION = 2,
  UGV_TAG_JSON    = 3,
  UGV_TAG_RADIO   = 4,
  UGV_TAG_ENC     = 5,
  UGV_TAG_POST    = 6,
  UGV_TAG_ACCEL   = 7,
  UGV_TAG_RADAR   = 8,
  UGV_TAG_GPS     = 9,
  UGV_TAG_CMD     = 10,
  UGV_TAG_INFO    = 11
};

enum UgvGpsKind {
  UGV_GPS_NONE = 0,
  UGV_GPS_RMC  = 1,
  UGV_GPS_GGA  = 2,
  UGV_GPS_BAUD = 3
};

/* Zero-allocation parsed telemetry output (flat POD struct across C ABI) */
typedef struct UgvParsedLine {
  int32_t tag;
  int32_t is_post_status;      /* 1 if STATUS: >>> ... <<< */
  int32_t has_accel;
  int32_t ax, ay, az;
  double  roll_deg;
  double  pitch_deg;

  int32_t has_radio;
  double  rssi_dbm;
  double  snr_db;
  int32_t has_latency;
  double  latency_ms;
  int32_t has_loss;
  double  packet_loss_pct;
  int32_t has_seq;
  int32_t seq_num;
  char    fsm[16];

  int32_t has_enc;
  double  left_kmh;
  double  right_kmh;
  double  odometer_m;
  int32_t has_stall;
  int32_t stalled;

  int32_t has_radar;
  int32_t radar_bytes;

  int32_t gps_kind;            /* UgvGpsKind */
  int32_t gps_baud;
  char    gps_fix;             /* 'A' or 'V' */
  char    gps_utc[12];
  int32_t has_latlon;
  double  lat;
  double  lon;
  int32_t has_speed;
  double  speed_kmh;
  int32_t has_course;
  double  course_deg;
  int32_t has_sats;
  int32_t satellites;
  int32_t has_alt;
  double  altitude_m;

  /* POST module fields */
  char    post_level[8];
  char    post_name[48];
  char    post_detail[192];
  char    chip_addr[16];
  char    chip_id[16];

  /* Cleaned printable ASCII line */
  char    cleaned[512];
} UgvParsedLine;

/* ---- Guidance & Differential-Drive Control Law POD ---- */
typedef struct UgvGuidanceIn {
  int32_t mode;                /* 0 = manual, 1 = route_plan */
  int32_t auto_running;
  int32_t sim_physics;
  int32_t fault_stall;
  int32_t has_target;
  int32_t holding;

  double  dt;
  double  lat;
  double  lon;
  double  est_heading_deg;
  int32_t heading_locked;
  double  max_speed_mps;
  double  odometer_m;

  double  manual_fwd;
  double  manual_turn;

  double  target_lat;
  double  target_lon;
  double  leg_speed_kmh;
  double  arrival_radius_m;
} UgvGuidanceIn;

typedef struct UgvGuidanceOut {
  double  lat;
  double  lon;
  double  est_heading_deg;
  int32_t heading_locked;
  double  speed_mps;
  double  left_kmh;
  double  right_kmh;
  double  odometer_m;

  int32_t cmd_ry;
  int32_t cmd_rx;
  int32_t pwm_left;
  int32_t pwm_right;

  int32_t has_target_metrics;
  double  target_dist_m;
  double  target_bearing_deg;
  double  heading_error_deg;
  int32_t reached_target;
  double  throttle_cmd;
  double  turn_cmd;
} UgvGuidanceOut;

/* ---- Deterministic Safety Alert FSM POD ---- */
#define UGV_ALERT_COUNT 8

enum UgvAlertCode {
  UGV_ALERT_LINK_LOST   = 0,
  UGV_ALERT_RF_DEGRADED = 1,
  UGV_ALERT_BATT_CRIT   = 2,
  UGV_ALERT_BATT_LOW    = 3,
  UGV_ALERT_HIGH_TILT   = 4,
  UGV_ALERT_TRACK_STALL = 5,
  UGV_ALERT_GPS_NO_FIX  = 6,
  UGV_ALERT_GEOFENCE    = 7
};

typedef struct UgvAlertRuleSlot {
  int32_t active;
  int32_t has_pending;
  double  pending_since;
  double  raised_ts;
} UgvAlertRuleSlot;

typedef struct UgvAlertContext {
  UgvAlertRuleSlot slots[UGV_ALERT_COUNT];
} UgvAlertContext;

typedef struct UgvAlertSnapshot {
  double  now;
  int32_t connected;
  double  last_rx_ts;
  int32_t fsm_is_failsafe;

  int32_t has_rssi;
  double  rssi_dbm;
  int32_t has_snr;
  double  snr_db;
  int32_t has_loss;
  double  loss_pct;

  int32_t has_volt;
  double  voltage_v;

  double  abs_roll_deg;
  double  abs_pitch_deg;

  int32_t stall;
  int32_t is_route_plan;
  int32_t gps_has_fix;

  int32_t home_set;
  double  geofence_m;
  double  home_dist_m;
} UgvAlertSnapshot;

typedef struct UgvAlertEvalResult {
  uint32_t active_mask;      /* bit i set if UgvAlertCode i is active */
  uint32_t raised_mask;      /* bit i set if newly raised on this tick */
  uint32_t cleared_mask;     /* bit i set if newly cleared on this tick */
  double   raised_ts[UGV_ALERT_COUNT];
} UgvAlertEvalResult;

/* ---- Fast Signal Statistics POD ---- */
typedef struct UgvSeriesStats {
  double min_val;
  double max_val;
  double avg_val;
  double stddev_val;
  double avg_jitter;
} UgvSeriesStats;

/* ---- Exported C API ---- */
UGV_API const char* ugv_core_version(void);

UGV_API void ugv_compute_roll_pitch(int32_t x, int32_t y, int32_t z, double* out_roll, double* out_pitch);
UGV_API void ugv_distance_bearing(double lat1, double lon1, double lat2, double lon2,
                                  double* out_dist_m, double* out_brg_deg);
UGV_API double ugv_wrap_angle_deg(double angle);
UGV_API int32_t ugv_verify_nmea_checksum(const char* line, size_t len);
UGV_API int32_t ugv_parse_line(const char* raw, size_t raw_len, UgvParsedLine* out);

UGV_API void ugv_rfbp_to_tank_pwm(int32_t st_r_ax_y, int32_t st_r_ax_x,
                                  int32_t* out_left, int32_t* out_right);
UGV_API void ugv_norm_to_rfbp(double throttle, double turn, int32_t* out_ry, int32_t* out_rx);
UGV_API void ugv_guidance_step(const UgvGuidanceIn* in, UgvGuidanceOut* out);

UGV_API void ugv_alerts_reset(UgvAlertContext* ctx);
UGV_API void ugv_alerts_evaluate(UgvAlertContext* ctx, const UgvAlertSnapshot* snap,
                                 UgvAlertEvalResult* out);

UGV_API void ugv_series_stats(const double* data, size_t count, UgvSeriesStats* out);

#ifdef __cplusplus
}
#endif
