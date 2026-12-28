"""Parsers for STM32H562 USART6 diagnostics, IMU (Roll/Pitch), RFBP/LoRa metrics, Encoders, Power (mAh), and GNSS."""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from guidance import distance_bearing_m
from native_bridge import NATIVE_CORE, TAG_NAMES


POST_LINE_RE = re.compile(r"^\[( OK |FAIL|WARN)\]\s+([^:]+):\s*(.+)$")
POST_STATUS_RE = re.compile(r"^STATUS:\s*>>>\s*(.+?)\s*<<<$")
ACCEL_RE = re.compile(r"^\[ACCEL\]\s+X:\s*(-?\d+)\s+Y:\s*(-?\d+)\s+Z:\s*(-?\d+)$")
POST_IMU_ACCEL_RE = re.compile(
    r"Found at (0x[0-9A-Fa-f]+), ID=(0x[0-9A-Fa-f]+)\s*\|\s*X:(-?\d+)\s+Y:(-?\d+)\s+Z:(-?\d+)"
)
RADAR_RE = re.compile(r"^\[RADAR\]\s+Packet rx\s+(\d+)\s+bytes$")
GPS_BAUD_RE = re.compile(r"^\[GPS\]\s+UART4 baud changed to\s+(\d+)$")
CMD_RE = re.compile(r"^\[CMD\]\s+.+$")
ALERT_RE = re.compile(r"^\[ALERT\]\s+.+$")
MISSION_RE = re.compile(r"^\[MISSION\]\s+.+$")
ENC_RE = re.compile(
    r"^\[ENC\]\s+L:\s*(-?\d+(?:\.\d+)?)\s+R:\s*(-?\d+(?:\.\d+)?)\s+ODO:\s*(\d+(?:\.\d+)?)(?:\s+STALL:\s*([01]))?$"
)
RADIO_RE = re.compile(
    r"^\[RADIO\]\s+RSSI:\s*(-?\d+(?:\.\d+)?)\s+SNR:\s*(-?\d+(?:\.\d+)?)"
    r"(?:\s+LAT:\s*(\d+(?:\.\d+)?)ms)?"
    r"(?:\s+FSM:\s*([A-Z]+))?"
    r"(?:\s+LOSS:\s*(\d+(?:\.\d+)?)%)?"
    r"(?:\s+SEQ:\s*(\d+))?$"
)


def compute_roll_pitch(x: int, y: int, z: int) -> tuple[float, float]:
    """Compute gravity-referenced Roll and Pitch (deg) from 3-axis accelerometer raw values."""
    if NATIVE_CORE.available:
        return NATIVE_CORE.compute_roll_pitch(x, y, z)
    if x == 0 and y == 0 and z == 0:
        return 0.0, 0.0
    roll = math.degrees(math.atan2(float(y), float(z)))
    pitch = math.degrees(math.atan2(float(-x), math.sqrt(float(y * y + z * z))))
    return round(roll, 1), round(pitch, 1)


def _nmea_to_decimal(coord: str, hemi: str) -> float | None:
    """Convert NMEA ddmm.mmmm / dddmm.mmmm string + hemisphere to decimal degrees."""
    if not coord or "." not in coord:
        return None
    try:
        dot_idx = coord.index(".")
        deg_len = dot_idx - 2
        if deg_len <= 0:
            return None
        degrees = int(coord[:deg_len])
        minutes = float(coord[deg_len:])
        decimal = degrees + minutes / 60.0
        if hemi in ("S", "W"):
            decimal = -decimal
        return round(decimal, 6)
    except ValueError:
        return None


def _verify_nmea_checksum(line: str) -> bool:
    """Validate optional *XX XOR checksum on an NMEA sentence."""
    if "*" not in line:
        return True
    body, _, csum_str = line[1:].partition("*")
    if len(csum_str) < 2:
        return False
    try:
        expected = int(csum_str[:2], 16)
    except ValueError:
        return False
    calc = 0
    for ch in body:
        calc ^= ord(ch)
    return calc == expected


def _update_home_vector(state: TelemetryState) -> None:
    g = state.gps
    if g.get("fix") != "A" or g.get("lat") is None or g.get("lon") is None:
        return
    lat, lon = float(g["lat"]), float(g["lon"])
    if not state.home["set"]:
        state.home["lat"] = lat
        state.home["lon"] = lon
        state.home["set"] = True
    dist, brg = distance_bearing_m(lat, lon, float(state.home["lat"]), float(state.home["lon"]))
    state.home["dist_m"] = round(dist, 1)
    state.home["bearing_deg"] = round(brg, 1)


@dataclass
class TelemetryState:
    source: str = "idle"
    connected: bool = False
    port: str = ""
    baudrate: int = 115200
    udp_port: int = 14550
    packets_rx: int = 0
    last_rx_ts: float = 0.0
    post_status: str = "POST: WAITING"
    subsystems: dict[str, dict[str, str]] = field(default_factory=dict)
    accel: dict[str, Any] = field(
        default_factory=lambda: {
            "x": 0,
            "y": 0,
            "z": 0,
            "roll_deg": 0.0,
            "pitch_deg": 0.0,
            "chip_addr": None,
            "chip_id": None,
            "updated_ts": 0.0,
        }
    )
    radar: dict[str, Any] = field(
        default_factory=lambda: {"last_bytes": 0, "packets": 0, "updated_ts": 0.0}
    )
    gps: dict[str, Any] = field(
        default_factory=lambda: {
            "fix": "V",
            "lat": None,
            "lon": None,
            "speed_kmh": 0.0,
            "course_deg": 0.0,
            "satellites": 0,
            "altitude_m": None,
            "baud": None,
            "utc": "",
            "updated_ts": 0.0,
        }
    )
    home: dict[str, Any] = field(
        default_factory=lambda: {
            "set": False,
            "lat": None,
            "lon": None,
            "dist_m": 0.0,
            "bearing_deg": 0.0,
            "geofence_m": 500.0,  # ~433 MHz / 10 dBm urban UGV LoRa budget
        }
    )
    power: dict[str, Any] = field(
        default_factory=lambda: {
            "voltage_v": None,
            "current_a": None,
            "power_w": None,
            "mah_used": 0.0,
            "wh_used": 0.0,
            "capacity_mah": 5000.0,
            "pct_est": None,
            "simulated": False,
            "updated_ts": 0.0,
        }
    )
    drive: dict[str, Any] = field(
        default_factory=lambda: {
            "left_kmh": 0.0,
            "right_kmh": 0.0,
            "odometer_m": 0.0,
            "stall_left": False,
            "stall_right": False,
            "updated_ts": 0.0,
        }
    )
    radio: dict[str, Any] = field(
        default_factory=lambda: {
            "rssi_dbm": None,
            "snr_db": None,
            "latency_ms": None,
            "jitter_ms": None,
            "fsm": "IDLE",
            "seq_num": None,
            "packet_loss_pct": 0.0,
            "crc_drops": 0,
            "link_mode": "USART6 / DIRECT",
            "updated_ts": 0.0,
        }
    )
    guidance: dict[str, Any] = field(default_factory=dict)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    recorder: dict[str, Any] = field(
        default_factory=lambda: {"active": False, "file": "", "records": 0, "started_ts": 0.0}
    )

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "connected": self.connected,
            "port": self.port,
            "baudrate": self.baudrate,
            "udp_port": self.udp_port,
            "packets_rx": self.packets_rx,
            "last_rx_ts": self.last_rx_ts,
            "post_status": self.post_status,
            "subsystems": self.subsystems,
            "accel": self.accel,
            "radar": self.radar,
            "gps": self.gps,
            "home": self.home,
            "power": self.power,
            "drive": self.drive,
            "radio": self.radio,
            "guidance": self.guidance,
            "alerts": self.alerts,
            "recorder": self.recorder,
        }


def parse_line(raw_line: str, state: TelemetryState) -> dict[str, str]:
    """Parse one ASCII/JSON telemetry line (accelerated by C++20 libugv_gcs_core), update state, and return log entry."""
    now = time.time()
    if NATIVE_CORE.available:
        return _parse_line_native(raw_line, state, now)
    cleaned = "".join(ch for ch in raw_line if 32 <= ord(ch) <= 126).strip()
    if not cleaned:
        return {"tag": "BIN", "text": "[non-printable/binary bytes skipped]", "ts": f"{now:.3f}"}

    if ALERT_RE.match(cleaned):
        return {"tag": "ALERT", "text": cleaned, "ts": f"{now:.3f}"}

    if MISSION_RE.match(cleaned):
        return {"tag": "MISSION", "text": cleaned, "ts": f"{now:.3f}"}

    prev_ts = state.last_rx_ts
    state.packets_rx += 1
    state.last_rx_ts = now

    if cleaned.startswith("{") and cleaned.endswith("}"):
        try:
            payload = json.loads(cleaned)
            _apply_json_telemetry(payload, state, now)
            if not (isinstance(payload.get("radio"), dict) and "latency_ms" in payload["radio"]):
                _record_arrival_latency(state, prev_ts, now)
            return {"tag": "JSON", "text": cleaned, "ts": f"{now:.3f}"}
        except json.JSONDecodeError:
            pass

    if match := RADIO_RE.match(cleaned):
        state.radio["rssi_dbm"] = float(match.group(1))
        state.radio["snr_db"] = float(match.group(2))
        if match.group(3) is not None:
            lat = float(match.group(3))
            prev_lat = state.radio.get("latency_ms")
            state.radio["latency_ms"] = lat
            if prev_lat is not None:
                state.radio["jitter_ms"] = round(abs(lat - float(prev_lat)), 1)
        else:
            _record_arrival_latency(state, prev_ts, now)
        if match.group(4) is not None:
            state.radio["fsm"] = match.group(4)
        if match.group(5) is not None:
            state.radio["packet_loss_pct"] = float(match.group(5))
        if match.group(6) is not None:
            state.radio["seq_num"] = int(match.group(6))
        state.radio["updated_ts"] = now
        return {"tag": "RADIO", "text": cleaned, "ts": f"{now:.3f}"}

    _record_arrival_latency(state, prev_ts, now)

    if match := ENC_RE.match(cleaned):
        state.drive["left_kmh"] = round(float(match.group(1)), 1)
        state.drive["right_kmh"] = round(float(match.group(2)), 1)
        state.drive["odometer_m"] = round(float(match.group(3)), 1)
        stalled = match.group(4) == "1" if match.group(4) is not None else False
        state.drive["stall_left"] = stalled
        state.drive["stall_right"] = stalled
        state.drive["updated_ts"] = now
        return {"tag": "ENC", "text": cleaned, "ts": f"{now:.3f}"}

    if match := POST_LINE_RE.match(cleaned):
        level = match.group(1).strip()
        name = match.group(2).strip()
        detail = match.group(3).strip()
        state.subsystems[name] = {"status": level, "detail": detail}
        if imu_m := POST_IMU_ACCEL_RE.search(detail):
            ax, ay, az = int(imu_m.group(3)), int(imu_m.group(4)), int(imu_m.group(5))
            roll, pitch = compute_roll_pitch(ax, ay, az)
            state.accel.update(
                {
                    "chip_addr": imu_m.group(1),
                    "chip_id": imu_m.group(2),
                    "x": ax,
                    "y": ay,
                    "z": az,
                    "roll_deg": roll,
                    "pitch_deg": pitch,
                    "updated_ts": now,
                }
            )
        return {"tag": "POST", "text": cleaned, "ts": f"{now:.3f}"}

    if match := POST_STATUS_RE.match(cleaned):
        state.post_status = match.group(1).strip()
        return {"tag": "POST", "text": cleaned, "ts": f"{now:.3f}"}

    if match := ACCEL_RE.match(cleaned):
        ax, ay, az = int(match.group(1)), int(match.group(2)), int(match.group(3))
        roll, pitch = compute_roll_pitch(ax, ay, az)
        state.accel["x"] = ax
        state.accel["y"] = ay
        state.accel["z"] = az
        state.accel["roll_deg"] = roll
        state.accel["pitch_deg"] = pitch
        state.accel["updated_ts"] = now
        return {"tag": "ACCEL", "text": cleaned, "ts": f"{now:.3f}"}

    if match := RADAR_RE.match(cleaned):
        state.radar["last_bytes"] = int(match.group(1))
        state.radar["packets"] += 1
        state.radar["updated_ts"] = now
        return {"tag": "RADAR", "text": cleaned, "ts": f"{now:.3f}"}

    if match := GPS_BAUD_RE.match(cleaned):
        state.gps["baud"] = int(match.group(1))
        return {"tag": "GPS", "text": cleaned, "ts": f"{now:.3f}"}

    if CMD_RE.match(cleaned):
        return {"tag": "CMD", "text": cleaned, "ts": f"{now:.3f}"}

    if cleaned.startswith("$") and _verify_nmea_checksum(cleaned):
        _parse_nmea(cleaned, state, now)
        return {"tag": "GPS", "text": cleaned, "ts": f"{now:.3f}"}

    return {"tag": "INFO", "text": cleaned, "ts": f"{now:.3f}"}


def _parse_line_native(raw_line: str, state: TelemetryState, now: float) -> dict[str, str]:
    p = NATIVE_CORE.parse_line(raw_line)
    tag = TAG_NAMES[p.tag] if 0 <= p.tag < len(TAG_NAMES) else "INFO"
    cleaned = p.cleaned.decode("ascii", errors="ignore")

    if tag == "BIN":
        return {"tag": "BIN", "text": "[non-printable/binary bytes skipped]", "ts": f"{now:.3f}"}
    if tag in ("ALERT", "MISSION"):
        return {"tag": tag, "text": cleaned, "ts": f"{now:.3f}"}

    prev_ts = state.last_rx_ts
    state.packets_rx += 1
    state.last_rx_ts = now

    if tag == "JSON":
        try:
            payload = json.loads(cleaned)
            _apply_json_telemetry(payload, state, now)
            if not (isinstance(payload.get("radio"), dict) and "latency_ms" in payload["radio"]):
                _record_arrival_latency(state, prev_ts, now)
            return {"tag": "JSON", "text": cleaned, "ts": f"{now:.3f}"}
        except json.JSONDecodeError:
            tag = "INFO"

    if tag == "RADIO" and p.has_radio:
        state.radio["rssi_dbm"] = float(p.rssi_dbm)
        state.radio["snr_db"] = float(p.snr_db)
        if p.has_latency:
            lat = float(p.latency_ms)
            prev_lat = state.radio.get("latency_ms")
            state.radio["latency_ms"] = lat
            if prev_lat is not None:
                state.radio["jitter_ms"] = round(abs(lat - float(prev_lat)), 1)
        else:
            _record_arrival_latency(state, prev_ts, now)
        fsm_s = p.fsm.decode("ascii", errors="ignore")
        if fsm_s:
            state.radio["fsm"] = fsm_s
        if p.has_loss:
            state.radio["packet_loss_pct"] = float(p.packet_loss_pct)
        if p.has_seq:
            state.radio["seq_num"] = int(p.seq_num)
        state.radio["updated_ts"] = now
        return {"tag": "RADIO", "text": cleaned, "ts": f"{now:.3f}"}

    _record_arrival_latency(state, prev_ts, now)

    if tag == "ENC" and p.has_enc:
        state.drive["left_kmh"] = float(p.left_kmh)
        state.drive["right_kmh"] = float(p.right_kmh)
        state.drive["odometer_m"] = float(p.odometer_m)
        stalled = bool(p.stalled) if p.has_stall else False
        state.drive["stall_left"] = stalled
        state.drive["stall_right"] = stalled
        state.drive["updated_ts"] = now
        return {"tag": "ENC", "text": cleaned, "ts": f"{now:.3f}"}

    if tag == "POST":
        detail = p.post_detail.decode("ascii", errors="ignore")
        if p.is_post_status:
            state.post_status = detail
        else:
            name = p.post_name.decode("ascii", errors="ignore")
            level = p.post_level.decode("ascii", errors="ignore")
            state.subsystems[name] = {"status": level, "detail": detail}
            if p.has_accel:
                state.accel.update(
                    {
                        "chip_addr": p.chip_addr.decode("ascii", errors="ignore") or None,
                        "chip_id": p.chip_id.decode("ascii", errors="ignore") or None,
                        "x": int(p.ax),
                        "y": int(p.ay),
                        "z": int(p.az),
                        "roll_deg": float(p.roll_deg),
                        "pitch_deg": float(p.pitch_deg),
                        "updated_ts": now,
                    }
                )
        return {"tag": "POST", "text": cleaned, "ts": f"{now:.3f}"}

    if tag == "ACCEL" and p.has_accel:
        state.accel["x"] = int(p.ax)
        state.accel["y"] = int(p.ay)
        state.accel["z"] = int(p.az)
        state.accel["roll_deg"] = float(p.roll_deg)
        state.accel["pitch_deg"] = float(p.pitch_deg)
        state.accel["updated_ts"] = now
        return {"tag": "ACCEL", "text": cleaned, "ts": f"{now:.3f}"}

    if tag == "RADAR" and p.has_radar:
        state.radar["last_bytes"] = int(p.radar_bytes)
        state.radar["packets"] += 1
        state.radar["updated_ts"] = now
        return {"tag": "RADAR", "text": cleaned, "ts": f"{now:.3f}"}

    if tag == "GPS":
        if p.gps_kind == 3:
            state.gps["baud"] = int(p.gps_baud)
        elif p.gps_kind in (1, 2):
            utc = p.gps_utc.decode("ascii", errors="ignore")
            if utc:
                state.gps["utc"] = utc
            fix = p.gps_fix.decode("ascii", errors="ignore") if p.gps_fix else "V"
            state.gps["fix"] = fix or "V"
            if p.has_sats:
                state.gps["satellites"] = int(p.satellites)
            if p.has_latlon:
                state.gps["lat"] = float(p.lat)
                state.gps["lon"] = float(p.lon)
            if p.has_speed:
                state.gps["speed_kmh"] = float(p.speed_kmh)
            if p.has_course:
                state.gps["course_deg"] = float(p.course_deg)
            if p.has_alt:
                state.gps["altitude_m"] = float(p.altitude_m)
            if state.gps["fix"] == "A":
                _update_home_vector(state)
            state.gps["updated_ts"] = now
        return {"tag": "GPS", "text": cleaned, "ts": f"{now:.3f}"}

    return {"tag": tag, "text": cleaned, "ts": f"{now:.3f}"}


def _parse_nmea(sentence: str, state: TelemetryState, now: float) -> None:
    body = sentence.split("*", 1)[0]
    parts = body.split(",")
    kind = parts[0][3:] if len(parts[0]) >= 6 else parts[0][1:]

    if kind == "RMC" and len(parts) >= 9:
        utc = parts[1][:6]
        if len(utc) == 6:
            state.gps["utc"] = f"{utc[0:2]}:{utc[2:4]}:{utc[4:6]}"
        status = parts[2] or "V"
        state.gps["fix"] = status
        if status == "A":
            lat = _nmea_to_decimal(parts[3], parts[4])
            lon = _nmea_to_decimal(parts[5], parts[6])
            if lat is not None and lon is not None:
                state.gps["lat"] = lat
                state.gps["lon"] = lon
            try:
                knots = float(parts[7]) if parts[7] else 0.0
                state.gps["speed_kmh"] = round(knots * 1.852, 2)
            except ValueError:
                pass
            try:
                state.gps["course_deg"] = round(float(parts[8]), 1) if parts[8] else 0.0
            except ValueError:
                pass
            _update_home_vector(state)
        state.gps["updated_ts"] = now

    elif kind == "GGA" and len(parts) >= 10:
        try:
            fix_q = int(parts[6]) if parts[6] else 0
            state.gps["fix"] = "A" if fix_q > 0 else "V"
            state.gps["satellites"] = int(parts[7]) if parts[7] else 0
            if fix_q > 0:
                lat = _nmea_to_decimal(parts[2], parts[3])
                lon = _nmea_to_decimal(parts[4], parts[5])
                if lat is not None and lon is not None:
                    state.gps["lat"] = lat
                    state.gps["lon"] = lon
                if parts[9]:
                    state.gps["altitude_m"] = round(float(parts[9]), 1)
                _update_home_vector(state)
        except ValueError:
            pass
        state.gps["updated_ts"] = now


def _record_arrival_latency(state: TelemetryState, prev_ts: float, now: float) -> None:
    """Measure inter-packet delta on live UART/UDP when explicit latency wasn't supplied."""
    if prev_ts > 0 and state.source in ("serial", "udp"):
        dt_ms = round((now - prev_ts) * 1000.0, 1)
        prev_lat = state.radio.get("latency_ms")
        state.radio["latency_ms"] = dt_ms
        if prev_lat is not None:
            state.radio["jitter_ms"] = round(abs(dt_ms - float(prev_lat)), 1)
        state.radio["updated_ts"] = now


def _apply_json_telemetry(payload: dict[str, Any], state: TelemetryState, now: float) -> None:
    """Support structured JSON packets from future LoRa/ESP32/RPi5 socket gateways."""
    if "accel" in payload and isinstance(payload["accel"], dict):
        for axis in ("x", "y", "z"):
            if axis in payload["accel"]:
                state.accel[axis] = int(payload["accel"][axis])
        roll, pitch = compute_roll_pitch(state.accel["x"], state.accel["y"], state.accel["z"])
        state.accel["roll_deg"] = roll
        state.accel["pitch_deg"] = pitch
        state.accel["updated_ts"] = now

    if "power" in payload and isinstance(payload["power"], dict):
        pw = payload["power"]
        prev_ts = float(state.power.get("updated_ts") or 0.0)
        volt = pw.get("voltage_v", state.power["voltage_v"])
        curr = pw.get("current_a", state.power["current_a"])
        watts = pw.get("power_w", round(float(volt) * float(curr), 1) if (volt is not None and curr is not None) else state.power["power_w"])

        # Coulomb counting (mAh) & energy (Wh) integration
        if prev_ts > 0 and curr is not None:
            dt_s = max(0.0, min(5.0, now - prev_ts))
            state.power["mah_used"] = round(float(state.power["mah_used"]) + float(curr) * 1000.0 * (dt_s / 3600.0), 2)
            if watts is not None:
                state.power["wh_used"] = round(float(state.power["wh_used"]) + float(watts) * (dt_s / 3600.0), 3)

        cap = float(pw.get("capacity_mah", state.power["capacity_mah"] or 5000.0))
        if volt is not None:
            # 3S Li-Ion voltage band (9.9V..12.6V) adjusted by coulomb count
            v_pct = max(0.0, min(100.0, ((float(volt) - 9.9) / (12.6 - 9.9)) * 100.0))
            c_pct = max(0.0, min(100.0, (1.0 - float(state.power["mah_used"]) / cap) * 100.0))
            pct_est = round(min(v_pct, c_pct) if float(volt) < 10.9 else (0.35 * v_pct + 0.65 * c_pct), 1)
        else:
            pct_est = state.power["pct_est"]

        state.power.update(
            {
                "voltage_v": volt,
                "current_a": curr,
                "power_w": watts,
                "capacity_mah": cap,
                "pct_est": pct_est,
                "simulated": bool(pw.get("simulated", False)),
                "updated_ts": now,
            }
        )

    if "drive" in payload and isinstance(payload["drive"], dict):
        state.drive.update(payload["drive"])
        state.drive["updated_ts"] = now

    if "radio" in payload and isinstance(payload["radio"], dict):
        r = payload["radio"]
        prev_lat = state.radio.get("latency_ms")
        state.radio.update(r)
        if "latency_ms" in r and prev_lat is not None and "jitter_ms" not in r:
            state.radio["jitter_ms"] = round(abs(float(r["latency_ms"]) - float(prev_lat)), 1)
        state.radio["updated_ts"] = now
