#include "ugv_core_abi.h"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace {

constexpr double kPi = 3.14159265358979323846;
constexpr double kDegToRad = kPi / 180.0;
constexpr double kRadToDeg = 180.0 / kPi;
constexpr double kEarthRadiusM = 6371000.0;

constexpr int32_t kThrottleDeadband = 6;
constexpr int32_t kSteeringDeadband = 6;
constexpr int32_t kMinStartingPwm = 200;
constexpr int32_t kMaxArr = 999;

inline double expoCurve(double v) noexcept {
  return 0.6 * v * v * v + 0.4 * v;
}

inline int32_t powerToPwm(double power) noexcept {
  const double ap = std::abs(power);
  if (ap < 0.02) return 0;
  const int32_t val = kMinStartingPwm + static_cast<int32_t>(ap * static_cast<double>(kMaxArr - kMinStartingPwm));
  return (power >= 0.0) ? val : -val;
}

inline double round1(double v) noexcept {
  return std::round(v * 10.0) / 10.0;
}

}  // namespace

extern "C" {

UGV_API void ugv_rfbp_to_tank_pwm(int32_t st_r_ax_y, int32_t st_r_ax_x,
                                  int32_t* out_left, int32_t* out_right) {
  int32_t th = st_r_ax_y - 64;
  int32_t st = st_r_ax_x - 64;
  if (std::abs(th) < kThrottleDeadband) th = 0;
  if (std::abs(st) < kSteeringDeadband) st = 0;

  if (th == 0 && st == 0) {
    if (out_left) *out_left = 0;
    if (out_right) *out_right = 0;
    return;
  }

  const double expoTh = expoCurve(static_cast<double>(th) / 64.0);
  const double expoSt = expoCurve(static_cast<double>(st) / 64.0);
  double left = expoTh - expoSt;
  double right = expoTh + expoSt;
  const double mag = std::max(std::abs(left), std::abs(right));
  if (mag > 1.0) {
    left /= mag;
    right /= mag;
  }

  if (out_left) *out_left = powerToPwm(left);
  if (out_right) *out_right = powerToPwm(right);
}

UGV_API void ugv_norm_to_rfbp(double throttle, double turn, int32_t* out_ry, int32_t* out_rx) {
  const double th = std::clamp(throttle, -1.0, 1.0);
  const double tn = std::clamp(turn, -1.0, 1.0);

  int32_t ry = static_cast<int32_t>(std::nearbyint((th + 1.0) * 0.5 * 127.0));
  int32_t rx = static_cast<int32_t>(std::nearbyint((tn + 1.0) * 0.5 * 127.0));
  ry = std::clamp(ry, 0, 127);
  rx = std::clamp(rx, 0, 127);

  if (std::abs(th) < 1e-3) ry = 64;
  if (std::abs(tn) < 1e-3) rx = 64;

  if (out_ry) *out_ry = ry;
  if (out_rx) *out_rx = rx;
}

UGV_API void ugv_guidance_step(const UgvGuidanceIn* in, UgvGuidanceOut* out) {
  if (!in || !out) return;
  std::memset(out, 0, sizeof(UgvGuidanceOut));

  const double dt = std::clamp(in->dt, 0.02, 0.5);
  double lat = in->lat;
  double lon = in->lon;
  double estHeading = in->est_heading_deg;
  int32_t headingLocked = in->heading_locked;
  double odometer = in->odometer_m;

  double throttleCmd = 0.0;
  double turnCmd = 0.0;
  double legMaxMps = in->max_speed_mps;

  if (in->has_target) {
    double dist = 0.0, brg = 0.0;
    ugv_distance_bearing(lat, lon, in->target_lat, in->target_lon, &dist, &brg);
    out->has_target_metrics = 1;
    out->target_dist_m = round1(dist);
    out->target_bearing_deg = round1(brg);
    out->heading_error_deg = round1(ugv_wrap_angle_deg(brg - estHeading));
    legMaxMps = std::min(in->max_speed_mps, in->leg_speed_kmh / 3.6);
  }

  if (in->mode == 0) {
    throttleCmd = in->manual_fwd;
    turnCmd = in->manual_turn;
  } else if (in->mode == 1 && in->auto_running && in->has_target && !in->holding) {
    if (out->target_dist_m <= in->arrival_radius_m) {
      out->reached_target = 1;
      throttleCmd = 0.0;
      turnCmd = 0.0;
    } else {
      const double err = out->heading_error_deg;
      turnCmd = std::clamp(err / 40.0, -1.0, 1.0);
      if (std::abs(err) > 50.0) {
        throttleCmd = 0.0;
      } else {
        const double align = std::max(0.0, std::cos(err * kDegToRad));
        const double brakeDist = std::max(12.0, legMaxMps * 1.4);
        const double distScale = std::clamp(out->target_dist_m / brakeDist, 0.08, 1.0);
        throttleCmd = distScale * align;
      }
    }
  }

  int32_t ry = 64, rx = 64;
  ugv_norm_to_rfbp(throttleCmd, turnCmd, &ry, &rx);
  int32_t pwmL = 0, pwmR = 0;
  ugv_rfbp_to_tank_pwm(ry, (turnCmd != 0.0) ? (127 - rx) : 64, &pwmL, &pwmR);

  double speedMps = 0.0;
  double leftKmh = 0.0;
  double rightKmh = 0.0;

  if (in->sim_physics) {
    constexpr double kMaxYawDps = 150.0;
    if (!in->fault_stall) {
      const double activeMax = (in->mode == 1 && in->auto_running) ? legMaxMps : in->max_speed_mps;
      speedMps = throttleCmd * activeMax;

      if (in->mode == 1 && in->auto_running && out->has_target_metrics &&
          speedMps > 0.0 && (speedMps * dt) > out->target_dist_m) {
        speedMps = out->target_dist_m / dt;
      }

      const double leftMps = std::clamp((throttleCmd + turnCmd * 0.45) * activeMax, -activeMax, activeMax);
      const double rightMps = std::clamp((throttleCmd - turnCmd * 0.45) * activeMax, -activeMax, activeMax);
      leftKmh = round1(leftMps * 3.6);
      rightKmh = round1(rightMps * 3.6);

      if (std::abs(turnCmd) > 0.01) {
        double yawStep = turnCmd * kMaxYawDps * dt;
        if (in->mode == 1 && in->auto_running && out->has_target_metrics) {
          if (std::abs(yawStep) > std::abs(out->heading_error_deg)) {
            yawStep = out->heading_error_deg;
          }
        }
        estHeading = std::fmod(estHeading + yawStep, 360.0);
        if (estHeading < 0.0) estHeading += 360.0;
      }

      if (std::abs(speedMps) > 0.05) {
        headingLocked = 1;
        const double rad = estHeading * kDegToRad;
        odometer = round1(odometer + std::abs(speedMps) * dt);
        const double dNorth = speedMps * std::cos(rad) * dt;
        const double dEast = speedMps * std::sin(rad) * dt;
        lat += (dNorth / kEarthRadiusM) * kRadToDeg;
        lon += (dEast / (kEarthRadiusM * std::cos(lat * kDegToRad))) * kRadToDeg;
      }
    }
  }

  out->lat = lat;
  out->lon = lon;
  out->est_heading_deg = estHeading;
  out->heading_locked = headingLocked;
  out->speed_mps = speedMps;
  out->left_kmh = leftKmh;
  out->right_kmh = rightKmh;
  out->odometer_m = odometer;
  out->cmd_ry = ry;
  out->cmd_rx = rx;
  out->pwm_left = pwmL;
  out->pwm_right = pwmR;
  out->throttle_cmd = throttleCmd;
  out->turn_cmd = turnCmd;
}

}  // extern "C"
