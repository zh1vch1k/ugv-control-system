#include "ugv_core_abi.h"

#include <cstring>

namespace {

inline void evalRule(UgvAlertRuleSlot& slot, int codeIdx, bool trig, bool clr,
                     double debounceS, double now, UgvAlertEvalResult& res) noexcept {
  const uint32_t bit = (1u << static_cast<uint32_t>(codeIdx));
  if (!slot.active) {
    if (trig) {
      if (!slot.has_pending) {
        slot.has_pending = 1;
        slot.pending_since = now;
      }
      if ((now - slot.pending_since) >= debounceS) {
        slot.active = 1;
        slot.has_pending = 0;
        slot.raised_ts = now;
        res.raised_mask |= bit;
      }
    } else {
      slot.has_pending = 0;
    }
  } else {
    if (clr && !trig) {
      slot.active = 0;
      slot.has_pending = 0;
      res.cleared_mask |= bit;
    }
  }

  if (slot.active) {
    res.active_mask |= bit;
    res.raised_ts[codeIdx] = slot.raised_ts;
  }
}

}  // namespace

extern "C" {

UGV_API void ugv_alerts_reset(UgvAlertContext* ctx) {
  if (!ctx) return;
  std::memset(ctx, 0, sizeof(UgvAlertContext));
}

UGV_API void ugv_alerts_evaluate(UgvAlertContext* ctx, const UgvAlertSnapshot* s,
                                 UgvAlertEvalResult* out) {
  if (!ctx || !s || !out) return;
  std::memset(out, 0, sizeof(UgvAlertEvalResult));

  const bool connected = (s->connected != 0);
  const double ageS = (connected && s->last_rx_ts > 0.0) ? (s->now - s->last_rx_ts) : 0.0;

  /* 0. LINK_LOST (CRIT) */
  const bool linkTrig = connected && (s->fsm_is_failsafe != 0 || (s->last_rx_ts > 0.0 && ageS > 0.45));
  const bool linkClr = (!connected) || (s->fsm_is_failsafe == 0 && ageS < 0.30);
  evalRule(ctx->slots[UGV_ALERT_LINK_LOST], UGV_ALERT_LINK_LOST, linkTrig, linkClr, 0.4, s->now, *out);

  /* 1. RF_DEGRADED (WARN) */
  const bool rfTrig = connected && (
      (s->has_rssi && s->rssi_dbm < -105.0) ||
      (s->has_snr && s->snr_db < -5.0) ||
      (s->has_loss && s->loss_pct > 15.0));
  const bool rfClr = (!connected) || (
      (!s->has_rssi || s->rssi_dbm >= -100.0) &&
      (!s->has_snr || s->snr_db >= -2.0) &&
      (!s->has_loss || s->loss_pct <= 10.0));
  evalRule(ctx->slots[UGV_ALERT_RF_DEGRADED], UGV_ALERT_RF_DEGRADED, rfTrig, rfClr, 1.2, s->now, *out);

  /* 2. BATT_CRIT (CRIT) */
  const bool battCritTrig = (s->has_volt != 0) && (s->voltage_v < 9.9);
  const bool battCritClr = (s->has_volt == 0) || (s->voltage_v >= 10.3);
  evalRule(ctx->slots[UGV_ALERT_BATT_CRIT], UGV_ALERT_BATT_CRIT, battCritTrig, battCritClr, 1.5, s->now, *out);

  /* 3. BATT_LOW (WARN) */
  const bool battLowTrig = (s->has_volt != 0) && (s->voltage_v >= 9.9 && s->voltage_v < 10.8);
  const bool battLowClr = (s->has_volt == 0) || (s->voltage_v >= 11.2) || battCritTrig;
  evalRule(ctx->slots[UGV_ALERT_BATT_LOW], UGV_ALERT_BATT_LOW, battLowTrig, battLowClr, 1.5, s->now, *out);

  /* 4. HIGH_TILT (WARN) */
  const bool tiltTrig = connected && (s->abs_roll_deg > 25.0 || s->abs_pitch_deg > 25.0);
  const bool tiltClr = (!connected) || (s->abs_roll_deg <= 20.0 && s->abs_pitch_deg <= 20.0);
  evalRule(ctx->slots[UGV_ALERT_HIGH_TILT], UGV_ALERT_HIGH_TILT, tiltTrig, tiltClr, 1.0, s->now, *out);

  /* 5. TRACK_STALL (CRIT) */
  evalRule(ctx->slots[UGV_ALERT_TRACK_STALL], UGV_ALERT_TRACK_STALL,
           connected && (s->stall != 0), (!connected) || (s->stall == 0), 0.8, s->now, *out);

  /* 6. GPS_NO_FIX (WARN) */
  const bool gpsTrig = connected && (s->is_route_plan != 0) && (s->gps_has_fix == 0);
  const bool gpsClr = (!connected) || (s->is_route_plan == 0) || (s->gps_has_fix != 0);
  evalRule(ctx->slots[UGV_ALERT_GPS_NO_FIX], UGV_ALERT_GPS_NO_FIX, gpsTrig, gpsClr, 1.5, s->now, *out);

  /* 7. GEOFENCE (WARN) */
  const bool geoTrig = connected && (s->home_set != 0) && (s->geofence_m > 0.0) && (s->home_dist_m > s->geofence_m);
  const bool geoClr = (!connected) || (s->geofence_m <= 0.0) || (s->home_dist_m <= (s->geofence_m * 0.92));
  evalRule(ctx->slots[UGV_ALERT_GEOFENCE], UGV_ALERT_GEOFENCE, geoTrig, geoClr, 0.6, s->now, *out);
}

}  // extern "C"
