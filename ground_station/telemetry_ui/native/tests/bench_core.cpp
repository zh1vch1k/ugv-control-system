#include "ugv_core_abi.h"

#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>

#define CHECK(cond)                                                               \
  do {                                                                            \
    if (!(cond)) {                                                                \
      std::cerr << "[FAIL] " << __FILE__ << ":" << __LINE__ << " -> " #cond "\n"; \
      return 1;                                                                   \
    }                                                                             \
  } while (0)

int main() {
  std::cout << "[C++20 Core] " << ugv_core_version() << "\n";

  // 1. Test telemetry parser (ACCEL, RADIO, ENC, POST+IMU, NMEA RMC)
  UgvParsedLine p{};
  const char* accelLine = "[ACCEL] X: -413 Y: -1 Z: 16299";
  CHECK(ugv_parse_line(accelLine, std::strlen(accelLine), &p) == 1);
  CHECK(p.tag == UGV_TAG_ACCEL && p.has_accel == 1);
  CHECK(p.ax == -413 && p.ay == -1 && p.az == 16299);
  CHECK(std::abs(p.pitch_deg - 1.5) < 0.2);

  const char* radioLine = "[RADIO] RSSI: -72.5 SNR: 8.5 LAT: 112ms FSM: ACTIVE LOSS: 0.4% SEQ: 42";
  CHECK(ugv_parse_line(radioLine, std::strlen(radioLine), &p) == 1);
  CHECK(p.tag == UGV_TAG_RADIO && p.has_radio == 1);
  CHECK(std::abs(p.rssi_dbm - (-72.5)) < 1e-6 && p.seq_num == 42 && std::strcmp(p.fsm, "ACTIVE") == 0);

  const char* encLine = "[ENC] L: 48.2 R: 47.9 ODO: 123.4 STALL: 1";
  CHECK(ugv_parse_line(encLine, std::strlen(encLine), &p) == 1);
  CHECK(p.tag == UGV_TAG_ENC && p.has_enc == 1 && p.stalled == 1);

  const char* postLine = "[ OK ] I2C3 IMU: Found at 0x6A, ID=0x6C | X:10 Y:-20 Z:16380";
  CHECK(ugv_parse_line(postLine, std::strlen(postLine), &p) == 1);
  CHECK(p.tag == UGV_TAG_POST && p.has_accel == 1 && std::strcmp(p.chip_addr, "0x6A") == 0);

  uint8_t csum = 0;
  const char* body = "GNRMC,123519,A,5000.2520,N,03613.8240,E,022.4,084.4,281226,,,A";
  for (const char* c = body; *c; ++c) csum ^= static_cast<uint8_t>(*c);
  char validNmea[128];
  std::snprintf(validNmea, sizeof(validNmea), "$%s*%02X", body, csum);
  CHECK(ugv_verify_nmea_checksum(validNmea, std::strlen(validNmea)) == 1);
  CHECK(ugv_parse_line(validNmea, std::strlen(validNmea), &p) == 1);
  CHECK(p.tag == UGV_TAG_GPS && p.gps_kind == UGV_GPS_RMC && p.gps_fix == 'A' && p.has_latlon == 1);

  // 2. Test guidance step at 200 km/h
  UgvGuidanceIn gin{};
  gin.mode = 1;
  gin.auto_running = 1;
  gin.sim_physics = 1;
  gin.has_target = 1;
  gin.dt = 0.15;
  gin.lat = 50.0042;
  gin.lon = 36.2304;
  gin.est_heading_deg = 0.0;
  gin.max_speed_mps = 55.6;
  gin.target_lat = 50.0080;
  gin.target_lon = 36.2304;
  gin.leg_speed_kmh = 200.0;
  gin.arrival_radius_m = 2.5;
  UgvGuidanceOut gout{};
  ugv_guidance_step(&gin, &gout);
  CHECK(gout.has_target_metrics == 1 && gout.target_dist_m > 400.0 && gout.speed_mps > 50.0);

  // 3. Test deterministic debounced Alert FSM
  UgvAlertContext actx{};
  ugv_alerts_reset(&actx);
  UgvAlertSnapshot asnap{};
  asnap.connected = 1;
  asnap.home_set = 1;
  asnap.geofence_m = 500.0;
  asnap.home_dist_m = 540.0;
  asnap.now = 100.0;
  UgvAlertEvalResult ares{};
  ugv_alerts_evaluate(&actx, &asnap, &ares);
  CHECK(ares.active_mask == 0);
  asnap.now = 100.7;
  ugv_alerts_evaluate(&actx, &asnap, &ares);
  CHECK((ares.active_mask & (1u << UGV_ALERT_GEOFENCE)) != 0);
  CHECK((ares.raised_mask & (1u << UGV_ALERT_GEOFENCE)) != 0);

  // 4. Test Welford series stats
  const double series[5] = {100.0, 110.0, 120.0, 110.0, 100.0};
  UgvSeriesStats st{};
  ugv_series_stats(series, 5, &st);
  CHECK(std::abs(st.min_val - 100.0) < 1e-6 && std::abs(st.max_val - 120.0) < 1e-6);
  CHECK(std::abs(st.avg_val - 108.0) < 1e-6 && std::abs(st.avg_jitter - 10.0) < 1e-6);

  // 5. Microbenchmark: 200,000 parses + 200,000 guidance steps
  constexpr int kIters = 200000;
  const auto t0 = std::chrono::steady_clock::now();
  volatile int sink = 0;
  for (int i = 0; i < kIters; ++i) {
    ugv_parse_line(radioLine, std::strlen(radioLine), &p);
    sink += p.seq_num;
  }
  const auto t1 = std::chrono::steady_clock::now();
  for (int i = 0; i < kIters; ++i) {
    ugv_guidance_step(&gin, &gout);
    sink += gout.pwm_left;
  }
  const auto t2 = std::chrono::steady_clock::now();

  const double parseNs = std::chrono::duration<double, std::nano>(t1 - t0).count() / kIters;
  const double guidNs = std::chrono::duration<double, std::nano>(t2 - t1).count() / kIters;
  std::cout << "[BENCH] ugv_parse_line:    " << parseNs << " ns/op (" << (1e9 / parseNs / 1e6) << " M ops/sec)\n";
  std::cout << "[BENCH] ugv_guidance_step: " << guidNs << " ns/op (" << (1e9 / guidNs / 1e6) << " M ops/sec)\n";
  std::cout << "[OK] All C++20 unit tests & benchmarks passed (sink=" << sink << ")\n";
  return 0;
}
