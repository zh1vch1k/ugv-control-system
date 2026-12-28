"""ctypes bridge to the compiled C++20 native core (libugv_gcs_core) with zero-dependency Python fallback."""

from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path
from typing import Any


TAG_NAMES = (
    "BIN",
    "ALERT",
    "MISSION",
    "JSON",
    "RADIO",
    "ENC",
    "POST",
    "ACCEL",
    "RADAR",
    "GPS",
    "CMD",
    "INFO",
)

UGV_ALERT_COUNT = 8
ALERT_SPECS = (
    ("LINK_LOST", "CRIT"),
    ("RF_DEGRADED", "WARN"),
    ("BATT_CRIT", "CRIT"),
    ("BATT_LOW", "WARN"),
    ("HIGH_TILT", "WARN"),
    ("TRACK_STALL", "CRIT"),
    ("GPS_NO_FIX", "WARN"),
    ("GEOFENCE", "WARN"),
)


class UgvParsedLine(ctypes.Structure):
    _fields_ = [
        ("tag", ctypes.c_int32),
        ("is_post_status", ctypes.c_int32),
        ("has_accel", ctypes.c_int32),
        ("ax", ctypes.c_int32),
        ("ay", ctypes.c_int32),
        ("az", ctypes.c_int32),
        ("roll_deg", ctypes.c_double),
        ("pitch_deg", ctypes.c_double),
        ("has_radio", ctypes.c_int32),
        ("rssi_dbm", ctypes.c_double),
        ("snr_db", ctypes.c_double),
        ("has_latency", ctypes.c_int32),
        ("latency_ms", ctypes.c_double),
        ("has_loss", ctypes.c_int32),
        ("packet_loss_pct", ctypes.c_double),
        ("has_seq", ctypes.c_int32),
        ("seq_num", ctypes.c_int32),
        ("fsm", ctypes.c_char * 16),
        ("has_enc", ctypes.c_int32),
        ("left_kmh", ctypes.c_double),
        ("right_kmh", ctypes.c_double),
        ("odometer_m", ctypes.c_double),
        ("has_stall", ctypes.c_int32),
        ("stalled", ctypes.c_int32),
        ("has_radar", ctypes.c_int32),
        ("radar_bytes", ctypes.c_int32),
        ("gps_kind", ctypes.c_int32),
        ("gps_baud", ctypes.c_int32),
        ("gps_fix", ctypes.c_char),
        ("gps_utc", ctypes.c_char * 12),
        ("has_latlon", ctypes.c_int32),
        ("lat", ctypes.c_double),
        ("lon", ctypes.c_double),
        ("has_speed", ctypes.c_int32),
        ("speed_kmh", ctypes.c_double),
        ("has_course", ctypes.c_int32),
        ("course_deg", ctypes.c_double),
        ("has_sats", ctypes.c_int32),
        ("satellites", ctypes.c_int32),
        ("has_alt", ctypes.c_int32),
        ("altitude_m", ctypes.c_double),
        ("post_level", ctypes.c_char * 8),
        ("post_name", ctypes.c_char * 48),
        ("post_detail", ctypes.c_char * 192),
        ("chip_addr", ctypes.c_char * 16),
        ("chip_id", ctypes.c_char * 16),
        ("cleaned", ctypes.c_char * 512),
    ]


class UgvGuidanceIn(ctypes.Structure):
    _fields_ = [
        ("mode", ctypes.c_int32),
        ("auto_running", ctypes.c_int32),
        ("sim_physics", ctypes.c_int32),
        ("fault_stall", ctypes.c_int32),
        ("has_target", ctypes.c_int32),
        ("holding", ctypes.c_int32),
        ("dt", ctypes.c_double),
        ("lat", ctypes.c_double),
        ("lon", ctypes.c_double),
        ("est_heading_deg", ctypes.c_double),
        ("heading_locked", ctypes.c_int32),
        ("max_speed_mps", ctypes.c_double),
        ("odometer_m", ctypes.c_double),
        ("manual_fwd", ctypes.c_double),
        ("manual_turn", ctypes.c_double),
        ("target_lat", ctypes.c_double),
        ("target_lon", ctypes.c_double),
        ("leg_speed_kmh", ctypes.c_double),
        ("arrival_radius_m", ctypes.c_double),
    ]


class UgvGuidanceOut(ctypes.Structure):
    _fields_ = [
        ("lat", ctypes.c_double),
        ("lon", ctypes.c_double),
        ("est_heading_deg", ctypes.c_double),
        ("heading_locked", ctypes.c_int32),
        ("speed_mps", ctypes.c_double),
        ("left_kmh", ctypes.c_double),
        ("right_kmh", ctypes.c_double),
        ("odometer_m", ctypes.c_double),
        ("cmd_ry", ctypes.c_int32),
        ("cmd_rx", ctypes.c_int32),
        ("pwm_left", ctypes.c_int32),
        ("pwm_right", ctypes.c_int32),
        ("has_target_metrics", ctypes.c_int32),
        ("target_dist_m", ctypes.c_double),
        ("target_bearing_deg", ctypes.c_double),
        ("heading_error_deg", ctypes.c_double),
        ("reached_target", ctypes.c_int32),
        ("throttle_cmd", ctypes.c_double),
        ("turn_cmd", ctypes.c_double),
    ]


class UgvAlertRuleSlot(ctypes.Structure):
    _fields_ = [
        ("active", ctypes.c_int32),
        ("has_pending", ctypes.c_int32),
        ("pending_since", ctypes.c_double),
        ("raised_ts", ctypes.c_double),
    ]


class UgvAlertContext(ctypes.Structure):
    _fields_ = [("slots", UgvAlertRuleSlot * UGV_ALERT_COUNT)]


class UgvAlertSnapshot(ctypes.Structure):
    _fields_ = [
        ("now", ctypes.c_double),
        ("connected", ctypes.c_int32),
        ("last_rx_ts", ctypes.c_double),
        ("fsm_is_failsafe", ctypes.c_int32),
        ("has_rssi", ctypes.c_int32),
        ("rssi_dbm", ctypes.c_double),
        ("has_snr", ctypes.c_int32),
        ("snr_db", ctypes.c_double),
        ("has_loss", ctypes.c_int32),
        ("loss_pct", ctypes.c_double),
        ("has_volt", ctypes.c_int32),
        ("voltage_v", ctypes.c_double),
        ("abs_roll_deg", ctypes.c_double),
        ("abs_pitch_deg", ctypes.c_double),
        ("stall", ctypes.c_int32),
        ("is_route_plan", ctypes.c_int32),
        ("gps_has_fix", ctypes.c_int32),
        ("home_set", ctypes.c_int32),
        ("geofence_m", ctypes.c_double),
        ("home_dist_m", ctypes.c_double),
    ]


class UgvAlertEvalResult(ctypes.Structure):
    _fields_ = [
        ("active_mask", ctypes.c_uint32),
        ("raised_mask", ctypes.c_uint32),
        ("cleared_mask", ctypes.c_uint32),
        ("raised_ts", ctypes.c_double * UGV_ALERT_COUNT),
    ]


class UgvSeriesStats(ctypes.Structure):
    _fields_ = [
        ("min_val", ctypes.c_double),
        ("max_val", ctypes.c_double),
        ("avg_val", ctypes.c_double),
        ("stddev_val", ctypes.c_double),
        ("avg_jitter", ctypes.c_double),
    ]


def _find_library() -> Path | None:
    base = Path(__file__).resolve().parent / "native" / "build"
    if sys.platform == "darwin":
        names = ("libugv_gcs_core.dylib",)
    elif sys.platform.startswith("win"):
        names = ("ugv_gcs_core.dll", "Release/ugv_gcs_core.dll")
    else:
        names = ("libugv_gcs_core.so",)
    for name in names:
        cand = base / name
        if cand.is_file():
            return cand
    return None


class NativeCoreBridge:
    """Thread-safe wrapper around libugv_gcs_core with call telemetry."""

    def __init__(self) -> None:
        self.lib_path: Path | None = _find_library()
        self.lib: ctypes.CDLL | None = None
        self.available: bool = False
        self.version: str = "Python Fallback"
        self.load_error: str = ""
        self.calls_parse: int = 0
        self.calls_guidance: int = 0
        self.calls_alerts: int = 0
        self._ema_parse_us: float = 0.0
        self._ema_guidance_us: float = 0.0

        if self.lib_path is not None:
            try:
                lib = ctypes.CDLL(str(self.lib_path))
                self._bind(lib)
                self.lib = lib
                self.version = lib.ugv_core_version().decode("utf-8", errors="replace")
                self.available = True
            except Exception as exc:
                self.load_error = str(exc)

    @staticmethod
    def _bind(lib: ctypes.CDLL) -> None:
        lib.ugv_core_version.argtypes = []
        lib.ugv_core_version.restype = ctypes.c_char_p

        lib.ugv_compute_roll_pitch.argtypes = [
            ctypes.c_int32, ctypes.c_int32, ctypes.c_int32,
            ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double),
        ]
        lib.ugv_compute_roll_pitch.restype = None

        lib.ugv_distance_bearing.argtypes = [
            ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double),
        ]
        lib.ugv_distance_bearing.restype = None

        lib.ugv_wrap_angle_deg.argtypes = [ctypes.c_double]
        lib.ugv_wrap_angle_deg.restype = ctypes.c_double

        lib.ugv_verify_nmea_checksum.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        lib.ugv_verify_nmea_checksum.restype = ctypes.c_int32

        lib.ugv_parse_line.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(UgvParsedLine)]
        lib.ugv_parse_line.restype = ctypes.c_int32

        lib.ugv_rfbp_to_tank_pwm.argtypes = [
            ctypes.c_int32, ctypes.c_int32,
            ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
        ]
        lib.ugv_rfbp_to_tank_pwm.restype = None

        lib.ugv_norm_to_rfbp.argtypes = [
            ctypes.c_double, ctypes.c_double,
            ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
        ]
        lib.ugv_norm_to_rfbp.restype = None

        lib.ugv_guidance_step.argtypes = [ctypes.POINTER(UgvGuidanceIn), ctypes.POINTER(UgvGuidanceOut)]
        lib.ugv_guidance_step.restype = None

        lib.ugv_alerts_reset.argtypes = [ctypes.POINTER(UgvAlertContext)]
        lib.ugv_alerts_reset.restype = None

        lib.ugv_alerts_evaluate.argtypes = [
            ctypes.POINTER(UgvAlertContext),
            ctypes.POINTER(UgvAlertSnapshot),
            ctypes.POINTER(UgvAlertEvalResult),
        ]
        lib.ugv_alerts_evaluate.restype = None

        lib.ugv_series_stats.argtypes = [
            ctypes.POINTER(ctypes.c_double), ctypes.c_size_t, ctypes.POINTER(UgvSeriesStats),
        ]
        lib.ugv_series_stats.restype = None

    def parse_line(self, raw_line: str) -> UgvParsedLine:
        assert self.lib is not None
        raw = raw_line.encode("latin-1", errors="ignore")
        out = UgvParsedLine()
        t0 = time.perf_counter_ns()
        self.lib.ugv_parse_line(raw, len(raw), ctypes.byref(out))
        dt_us = (time.perf_counter_ns() - t0) / 1000.0
        self.calls_parse += 1
        self._ema_parse_us = dt_us if self._ema_parse_us == 0.0 else (0.9 * self._ema_parse_us + 0.1 * dt_us)
        return out

    def compute_roll_pitch(self, x: int, y: int, z: int) -> tuple[float, float]:
        assert self.lib is not None
        r, p = ctypes.c_double(0.0), ctypes.c_double(0.0)
        self.lib.ugv_compute_roll_pitch(int(x), int(y), int(z), ctypes.byref(r), ctypes.byref(p))
        return float(r.value), float(p.value)

    def distance_bearing(self, lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
        assert self.lib is not None
        d, b = ctypes.c_double(0.0), ctypes.c_double(0.0)
        self.lib.ugv_distance_bearing(lat1, lon1, lat2, lon2, ctypes.byref(d), ctypes.byref(b))
        return float(d.value), float(b.value)

    def wrap_angle_deg(self, angle: float) -> float:
        assert self.lib is not None
        return float(self.lib.ugv_wrap_angle_deg(angle))

    def rfbp_to_tank_pwm(self, ry: int, rx: int) -> tuple[int, int]:
        assert self.lib is not None
        l, r = ctypes.c_int32(0), ctypes.c_int32(0)
        self.lib.ugv_rfbp_to_tank_pwm(int(ry), int(rx), ctypes.byref(l), ctypes.byref(r))
        return int(l.value), int(r.value)

    def norm_to_rfbp(self, throttle: float, turn: float) -> tuple[int, int]:
        assert self.lib is not None
        ry, rx = ctypes.c_int32(64), ctypes.c_int32(64)
        self.lib.ugv_norm_to_rfbp(float(throttle), float(turn), ctypes.byref(ry), ctypes.byref(rx))
        return int(ry.value), int(rx.value)

    def guidance_step(self, gin: UgvGuidanceIn) -> UgvGuidanceOut:
        assert self.lib is not None
        gout = UgvGuidanceOut()
        t0 = time.perf_counter_ns()
        self.lib.ugv_guidance_step(ctypes.byref(gin), ctypes.byref(gout))
        dt_us = (time.perf_counter_ns() - t0) / 1000.0
        self.calls_guidance += 1
        self._ema_guidance_us = dt_us if self._ema_guidance_us == 0.0 else (0.9 * self._ema_guidance_us + 0.1 * dt_us)
        return gout

    def alerts_reset(self, ctx: UgvAlertContext) -> None:
        assert self.lib is not None
        self.lib.ugv_alerts_reset(ctypes.byref(ctx))

    def alerts_evaluate(self, ctx: UgvAlertContext, snap: UgvAlertSnapshot) -> UgvAlertEvalResult:
        assert self.lib is not None
        out = UgvAlertEvalResult()
        self.lib.ugv_alerts_evaluate(ctypes.byref(ctx), ctypes.byref(snap), ctypes.byref(out))
        self.calls_alerts += 1
        return out

    def status(self) -> dict[str, Any]:
        return {
            "native_cpp": self.available,
            "version": self.version,
            "library": self.lib_path.name if self.lib_path else "",
            "load_error": self.load_error,
            "calls_parse": self.calls_parse,
            "calls_guidance": self.calls_guidance,
            "calls_alerts": self.calls_alerts,
            "parse_us": round(self._ema_parse_us, 2),
            "guidance_us": round(self._ema_guidance_us, 2),
        }


NATIVE_CORE = NativeCoreBridge()
