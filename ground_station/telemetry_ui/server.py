"""Cross-platform UGV Ground Telemetry Server (Serial + UDP + Demo + Guidance + Alerts + Black-Box REC)."""

from __future__ import annotations

import argparse
import json
import mimetypes
import queue
import socket
import threading
import time
import webbrowser
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from alerts import AlertEngine
from guidance import DriveGuidanceController
from native_bridge import NATIVE_CORE
from parser import TelemetryState, parse_line
from recorder import BlackBoxRecorder
from simulator import demo_stream
from video_bridge import VideoBridge

try:
    import serial
    import serial.tools.list_ports

    HAS_PYSERIAL = True
except ImportError:
    HAS_PYSERIAL = False


STATIC_DIR = Path(__file__).resolve().parent / "static"


class TelemetryHub:
    """Thread-safe hub managing telemetry source, drive/guidance, debounced alerts, black-box recorder, and SSE."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.guidance = DriveGuidanceController()
        self.alerts = AlertEngine()
        self.recorder = BlackBoxRecorder()
        self.video = VideoBridge(on_status_change=self.broadcast_video_state)
        self.state = TelemetryState(guidance=self.guidance.to_dict(), recorder=self.recorder.status())
        self.logs: deque[dict[str, str]] = deque(maxlen=250)
        self._subscribers: list[queue.Queue[str]] = []
        self._last_broadcast_ts = 0.0

        self._worker: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._udp_sock: socket.socket | None = None
        self._shutdown_event = threading.Event()
        self._video_hb_thread = threading.Thread(
            target=self._video_heartbeat_loop, daemon=True, name="video-status-hb"
        )
        self._video_hb_thread.start()

    def _snapshot_locked(self) -> dict[str, Any]:
        self.state.guidance = self.guidance.to_dict()
        self.state.recorder = self.recorder.status()
        snap = self.state.to_snapshot()
        snap["video"] = self.video.get_status()
        snap["engine"] = NATIVE_CORE.status()
        return snap

    def _video_heartbeat_loop(self) -> None:
        while not self._shutdown_event.wait(1.0):
            if not self.video.get_status().get("running"):
                continue
            if (time.time() - self._last_broadcast_ts) >= 0.85:
                self.broadcast_video_state()

    def broadcast_video_state(self) -> None:
        with self._lock:
            snap = self._snapshot_locked()
        self._broadcast({"type": "state", "state": snap, "logs": []})

    def shutdown(self) -> None:
        self._shutdown_event.set()
        self.video.stop()
        self.recorder.stop()
        self.stop_source()

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=100)
        with self._lock:
            self._subscribers.append(q)
            snapshot = {
                "type": "init",
                "state": self._snapshot_locked(),
                "logs": list(self.logs),
            }
        q.put_nowait(json.dumps(snapshot))
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self, event: dict[str, Any]) -> None:
        payload = json.dumps(event)
        self._last_broadcast_ts = time.time()
        with self._lock:
            dead: list[queue.Queue[str]] = []
            for q in self._subscribers:
                try:
                    if q.full():
                        q.get_nowait()
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self._subscribers.remove(q)

    def stop_source(self) -> None:
        self._stop_event.set()
        if self._udp_sock is not None:
            try:
                self._udp_sock.close()
            except OSError:
                pass
            self._udp_sock = None
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=1.5)
        self._worker = None
        with self._lock:
            self.state.connected = False
            self.state.source = "idle"
            self.state.radio["fsm"] = "IDLE"
            self.guidance.set_manual_drive(0.0, 0.0)
            self.guidance.set_auto_running(False)
            self.guidance.sim_fault = ""
            self.alerts.reset()
            self.state.alerts = []
            snapshot = self._snapshot_locked()
        self._broadcast({"type": "state", "state": snapshot, "logs": []})

    def start_demo(self) -> dict[str, Any]:
        self.stop_source()
        self._stop_event.clear()
        with self._lock:
            self.guidance = DriveGuidanceController()
            self.alerts.reset()
            self.state = TelemetryState(
                source="demo",
                connected=True,
                port="SIMULATOR",
                radio={
                    "rssi_dbm": -68.0,
                    "snr_db": 9.2,
                    "latency_ms": 118.0,
                    "jitter_ms": 0.0,
                    "fsm": "ACTIVE",
                    "seq_num": 0,
                    "packet_loss_pct": 0.4,
                    "crc_drops": 0,
                    "link_mode": "DEMO / LORA SIM",
                    "updated_ts": 0.0,
                },
                guidance=self.guidance.to_dict(),
                recorder=self.recorder.status(),
            )
            self.logs.clear()

        def _get_home() -> tuple[float, float] | None:
            with self._lock:
                if self.state.home.get("set") and self.state.home.get("lat") is not None:
                    return (float(self.state.home["lat"]), float(self.state.home["lon"]))
                return (self.guidance.lat, self.guidance.lon)

        def _run() -> None:
            for batch in demo_stream(self.guidance, _get_home):
                if self._stop_event.is_set():
                    break
                self._ingest_lines(batch)
                self._stop_event.wait(0.15)

        self._worker = threading.Thread(target=_run, daemon=True, name="demo-telemetry")
        self._worker.start()
        return {"ok": True, "mode": "demo"}

    def start_serial(self, port: str, baudrate: int = 115200) -> dict[str, Any]:
        if not HAS_PYSERIAL:
            return {"ok": False, "error": "pyserial is not installed in this Python environment"}
        if not port:
            return {"ok": False, "error": "Serial port is required"}

        self.stop_source()
        try:
            ser = serial.Serial(port, baudrate=baudrate, timeout=0.2)
        except Exception as exc:
            return {"ok": False, "error": f"Failed to open {port}: {exc}"}

        self._stop_event.clear()
        with self._lock:
            self.alerts.reset()
            self.state = TelemetryState(
                source="serial",
                connected=True,
                port=port,
                baudrate=baudrate,
                radio={
                    "rssi_dbm": None,
                    "snr_db": None,
                    "latency_ms": None,
                    "jitter_ms": None,
                    "fsm": "ACTIVE",
                    "seq_num": None,
                    "packet_loss_pct": 0.0,
                    "crc_drops": 0,
                    "link_mode": f"SERIAL {baudrate}",
                    "updated_ts": 0.0,
                },
                guidance=self.guidance.to_dict(),
                recorder=self.recorder.status(),
            )
            self.logs.clear()
            snapshot = self._snapshot_locked()

        self._broadcast({"type": "state", "state": snapshot, "logs": []})

        def _run() -> None:
            try:
                while not self._stop_event.is_set():
                    raw = ser.readline()
                    if raw:
                        text = raw.decode("ascii", errors="replace")
                        self._ingest_lines([text])
                    else:
                        self._check_watchdog_alerts()
            except Exception as exc:
                self._ingest_lines([f"[SERIAL ERROR] {exc}"])
            finally:
                ser.close()
                with self._lock:
                    self.state.connected = False
                    self.state.radio["fsm"] = "IDLE"
                    snapshot = self._snapshot_locked()
                self._broadcast({"type": "state", "state": snapshot, "logs": []})

        self._worker = threading.Thread(target=_run, daemon=True, name="serial-telemetry")
        self._worker.start()
        return {"ok": True, "mode": "serial", "port": port, "baudrate": baudrate}

    def start_udp(self, udp_port: int = 14550) -> dict[str, Any]:
        video_reserved = self.video.active_udp_ports() | {int(self.video.repo_config["network"]["port"])}
        if udp_port in video_reserved:
            return {
                "ok": False,
                "error": (
                    f"UDP :{udp_port} is reserved for RPi5 Video/Metadata (H.264 MPEG-TS). "
                    "Use 14550 for telemetry and click CAM0 LINK for video."
                ),
            }
        self.stop_source()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", udp_port))
        except OSError as exc:
            sock.close()
            return {"ok": False, "error": f"Cannot bind UDP 0.0.0.0:{udp_port}: {exc}"}
        sock.settimeout(0.25)
        self._udp_sock = sock

        self._stop_event.clear()
        with self._lock:
            self.alerts.reset()
            self.state = TelemetryState(
                source="udp",
                connected=True,
                udp_port=udp_port,
                radio={
                    "rssi_dbm": None,
                    "snr_db": None,
                    "latency_ms": None,
                    "jitter_ms": None,
                    "fsm": "ACTIVE",
                    "seq_num": None,
                    "packet_loss_pct": 0.0,
                    "crc_drops": 0,
                    "link_mode": f"UDP :{udp_port}",
                    "updated_ts": 0.0,
                },
                guidance=self.guidance.to_dict(),
                recorder=self.recorder.status(),
            )
            self.logs.clear()
            snapshot = self._snapshot_locked()

        self._broadcast({"type": "state", "state": snapshot, "logs": []})

        def _run() -> None:
            try:
                while not self._stop_event.is_set():
                    try:
                        data, _ = sock.recvfrom(4096)
                    except socket.timeout:
                        self._check_watchdog_alerts()
                        continue
                    except OSError:
                        break
                    text = data.decode("utf-8", errors="replace")
                    lines = [ln for ln in text.splitlines() if ln.strip()]
                    if lines:
                        self._ingest_lines(lines)
            finally:
                try:
                    sock.close()
                except OSError:
                    pass
                with self._lock:
                    self.state.connected = False
                    self.state.radio["fsm"] = "IDLE"
                    snapshot = self._snapshot_locked()
                self._broadcast({"type": "state", "state": snapshot, "logs": []})

        self._worker = threading.Thread(target=_run, daemon=True, name="udp-telemetry")
        self._worker.start()
        return {"ok": True, "mode": "udp", "udp_port": udp_port}

    def start_video(
        self,
        mode: str = "udp",
        port: int | None = None,
        url: str = "",
        meta_port: int | None = None,
    ) -> dict[str, Any]:
        res = self.video.start(mode=mode, port=port, url=url, meta_port=meta_port)
        v = res.get("video", {})
        msg = (
            f"[CMD] VIDEO LINK {v.get('source_url', '')} (META :{v.get('meta_port', 1222)})"
            if res.get("ok")
            else f"[CMD] VIDEO ERR: {res.get('error', 'unknown')}"
        )
        with self._lock:
            entry = parse_line(msg, self.state)
            self.logs.append(entry)
            snapshot = self._snapshot_locked()
        self._broadcast({"type": "tick", "state": snapshot, "logs": [entry]})
        return res

    def stop_video(self) -> dict[str, Any]:
        res = self.video.stop()
        with self._lock:
            entry = parse_line("[CMD] VIDEO CHANNEL STANDBY", self.state)
            self.logs.append(entry)
            snapshot = self._snapshot_locked()
        self._broadcast({"type": "tick", "state": snapshot, "logs": [entry]})
        return res

    def toggle_recording(self, active: bool) -> dict[str, Any]:
        with self._lock:
            if active:
                rec_status = self.recorder.start(source=self.state.source)
                entry = parse_line(f"[CMD] REC START -> {rec_status['file']}", self.state)
            else:
                prev_file = self.recorder.filepath
                prev_recs = self.recorder.records
                rec_status = self.recorder.stop()
                entry = parse_line(f"[CMD] REC STOP ({prev_file}, {prev_recs} lines)", self.state)
            self.logs.append(entry)
            self.state.recorder = rec_status
            snapshot = self._snapshot_locked()
        self._broadcast({"type": "tick", "state": snapshot, "logs": [entry]})
        return {"ok": True, "recorder": rec_status}

    def apply_control(self, body: dict[str, Any]) -> dict[str, Any]:
        action = str(body.get("action", ""))
        log_entries: list[dict[str, str]] = []

        with self._lock:
            if self.state.source in ("serial", "udp") and self.state.gps.get("fix") == "A":
                lat = self.state.gps.get("lat")
                lon = self.state.gps.get("lon")
                if lat is not None and lon is not None:
                    self.guidance.lat = float(lat)
                    self.guidance.lon = float(lon)

            if action == "set_mode":
                self.guidance.set_mode(str(body.get("mode", "manual")))
            elif action == "manual_drive":
                self.guidance.set_manual_drive(float(body.get("fwd", 0.0)), float(body.get("turn", 0.0)))
            elif action == "add_waypoint":
                ms = self.guidance.add_waypoint(
                    float(body["lat"]),
                    float(body["lon"]),
                    name=str(body.get("name", "")),
                    speed_kmh=float(body.get("speed_kmh", 80.0)),
                    hold_s=float(body.get("hold_s", 0.0)),
                    actions=body.get("actions"),
                )
                log_entries.append(
                    parse_line(
                        f"[CMD] MILESTONE {ms.name} ({ms.lat:.6f}, {ms.lon:.6f}) @ {ms.speed_kmh:.0f}km/h",
                        self.state,
                    )
                )
            elif action == "update_milestone":
                ok = self.guidance.update_milestone(int(body["index"]), body)
                if not ok:
                    return {"ok": False, "error": "Invalid milestone index"}
            elif action == "delete_milestone":
                ok = self.guidance.delete_milestone(int(body["index"]))
                if not ok:
                    return {"ok": False, "error": "Invalid milestone index"}
            elif action == "append_rth_backtrack":
                h_lat = float(self.state.home["lat"]) if self.state.home.get("set") else self.guidance.lat
                h_lon = float(self.state.home["lon"]) if self.state.home.get("set") else self.guidance.lon
                added = self.guidance.append_rth_backtrack(h_lat, h_lon)
                log_entries.append(parse_line(f"[MISSION] APPENDED REVERSE-ROUTE RTH (+{added} milestones)", self.state))
            elif action == "import_mission":
                items = body.get("milestones", [])
                if not isinstance(items, list):
                    return {"ok": False, "error": "milestones list required"}
                self.guidance.clear_waypoints()
                for item in items:
                    self.guidance.add_waypoint(
                        float(item["lat"]),
                        float(item["lon"]),
                        name=str(item.get("name", "")),
                        speed_kmh=float(item.get("speed_kmh", 80.0)),
                        hold_s=float(item.get("hold_s", 0.0)),
                        actions=item.get("actions"),
                    )
                log_entries.append(parse_line(f"[MISSION] IMPORTED {len(self.guidance.milestones)} milestones", self.state))
            elif action == "clear_waypoints":
                self.guidance.clear_waypoints()
                log_entries.append(parse_line("[CMD] TARGETS CLEARED", self.state))
            elif action == "auto_start":
                self.guidance.set_auto_running(True)
                log_entries.append(parse_line("[CMD] AUTO GUIDANCE START", self.state))
            elif action == "auto_stop":
                self.guidance.set_auto_running(False)
                self.guidance.set_manual_drive(0.0, 0.0)
                log_entries.append(parse_line("[CMD] EMERGENCY/HOLD STOP -> RY:64 RX:64", self.state))
            elif action == "set_home":
                lat = self.state.gps.get("lat") or self.guidance.lat
                lon = self.state.gps.get("lon") or self.guidance.lon
                self.state.home.update({"set": True, "lat": lat, "lon": lon, "dist_m": 0.0, "bearing_deg": 0.0})
                log_entries.append(parse_line(f"[CMD] HOME ANCHORED ({lat:.6f}, {lon:.6f})", self.state))
            elif action == "set_geofence":
                radius_m = max(0.0, min(10000.0, float(body.get("radius_m", 500.0))))
                self.state.home["geofence_m"] = radius_m
                label = f"{int(radius_m)}m" if radius_m > 0 else "OFF"
                log_entries.append(parse_line(f"[CMD] GEOFENCE RADIUS -> {label}", self.state))
            elif action == "sim_fault":
                fault = str(body.get("fault", ""))
                if fault not in ("", "stall", "low_batt", "rf_drop", "tilt"):
                    return {"ok": False, "error": f"Unknown fault type: {fault}"}
                self.guidance.sim_fault = fault
                log_entries.append(parse_line(f"[CMD] FAULT SIM -> {fault.upper() if fault else 'CLEAR'}", self.state))
            else:
                return {"ok": False, "error": f"Unknown control action: {action}"}

            g_dict = self.guidance.step(sim_physics=(self.state.source == "demo"))
            self.state.guidance = g_dict
            for entry in log_entries:
                self.logs.append(entry)
            self._evaluate_alerts_locked(log_entries)
            snapshot = self._snapshot_locked()

        self._broadcast({"type": "tick" if log_entries else "state", "state": snapshot, "logs": log_entries})
        return {"ok": True, "guidance": g_dict}

    def _evaluate_alerts_locked(self, entries: list[dict[str, str]]) -> None:
        active, alert_lines = self.alerts.evaluate(self.state.to_snapshot())
        self.state.alerts = active
        for line in alert_lines:
            ev = parse_line(line, self.state)
            self.logs.append(ev)
            entries.append(ev)

    def _check_watchdog_alerts(self) -> None:
        entries: list[dict[str, str]] = []
        with self._lock:
            prev_alerts = self.state.alerts
            self._evaluate_alerts_locked(entries)
            if not entries and self.state.alerts == prev_alerts:
                return
            snapshot = self._snapshot_locked()
            self.recorder.write_tick(snapshot, entries)
        self._broadcast({"type": "tick" if entries else "state", "state": snapshot, "logs": entries})

    def _ingest_lines(self, lines: list[str]) -> None:
        entries: list[dict[str, str]] = []
        with self._lock:
            for line in lines:
                entry = parse_line(line, self.state)
                self.logs.append(entry)
                entries.append(entry)
            if self.state.source in ("serial", "udp") and self.state.gps.get("fix") == "A":
                lat = self.state.gps.get("lat")
                lon = self.state.gps.get("lon")
                if lat is not None and lon is not None:
                    self.guidance.lat = float(lat)
                    self.guidance.lon = float(lon)
                    self.guidance.step(sim_physics=False)
            rec_cmd = self.guidance.pop_rec_cmd()
            if rec_cmd is True and not self.recorder.active:
                rec_st = self.recorder.start(source=self.state.source)
                ev = parse_line(f"[MISSION] AUTO REC START -> {rec_st['file']}", self.state)
                self.logs.append(ev)
                entries.append(ev)
            elif rec_cmd is False and self.recorder.active:
                prev_f = self.recorder.filepath
                self.recorder.stop()
                ev = parse_line(f"[MISSION] AUTO REC STOP ({prev_f})", self.state)
                self.logs.append(ev)
                entries.append(ev)

            self.state.guidance = self.guidance.to_dict()
            self._evaluate_alerts_locked(entries)
            # Safety interlock: halt autonomous mission if UGV breaches LoRa Geofence radius
            if self.guidance.auto_running and any(a["code"] == "GEOFENCE" for a in self.state.alerts):
                self.guidance.set_auto_running(False)
                self.guidance.status_text = "GEOFENCE HALT"
                self.state.guidance = self.guidance.to_dict()
                ev = parse_line("[ALERT] WARN GEOFENCE_HALT: Auto-mission paused at LoRa boundary", self.state)
                self.logs.append(ev)
                entries.append(ev)
            snapshot = self._snapshot_locked()
            self.recorder.write_tick(snapshot, entries)
            self.state.recorder = self.recorder.status()
            snapshot["recorder"] = self.state.recorder
        self._broadcast({"type": "tick", "state": snapshot, "logs": entries})


def list_serial_ports() -> list[dict[str, str]]:
    if not HAS_PYSERIAL:
        return []
    ports = []
    for p in serial.tools.list_ports.comports():
        ports.append({"device": p.device, "description": p.description or ""})
    return ports


def make_handler(hub: TelemetryHub) -> type[BaseHTTPRequestHandler]:
    class TelemetryRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                return {}

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]

            if path == "/api/ports":
                self._send_json({"pyserial": HAS_PYSERIAL, "ports": list_serial_ports()})
                return

            if path == "/api/status":
                with hub._lock:
                    snap = hub._snapshot_locked()
                self._send_json(snap)
                return

            if path == "/api/video/status":
                self._send_json(hub.video.get_status())
                return

            if path == "/api/video/snapshot":
                jpg = hub.video.get_latest_jpeg()
                if not jpg:
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpg)
                return

            if path == "/api/video":
                if not hub.video.get_status().get("running"):
                    self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "Video bridge is not running")
                    return
                boundary = hub.video.BOUNDARY
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={boundary}")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("Pragma", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    for frame in hub.video.iter_mjpeg_frames():
                        part = (
                            f"--{boundary}\r\n"
                            f"Content-Type: image/jpeg\r\n"
                            f"Content-Length: {len(frame)}\r\n\r\n"
                        ).encode("ascii") + frame + b"\r\n"
                        self.wfile.write(part)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                return

            if path == "/api/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()

                sub_q = hub.subscribe()
                try:
                    while True:
                        try:
                            payload = sub_q.get(timeout=15.0)
                            frame = f"data: {payload}\n\n".encode("utf-8")
                        except queue.Empty:
                            frame = b": keepalive\n\n"
                        self.wfile.write(frame)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    hub.unsubscribe(sub_q)
                return

            rel = "index.html" if path == "/" else path.lstrip("/")
            target = (STATIC_DIR / rel).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return

            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            body = self._read_json_body()

            if path == "/api/connect":
                mode = body.get("mode", "demo")
                if mode == "demo":
                    res = hub.start_demo()
                elif mode == "serial":
                    res = hub.start_serial(
                        port=str(body.get("port", "")),
                        baudrate=int(body.get("baudrate", 115200)),
                    )
                elif mode == "udp":
                    res = hub.start_udp(udp_port=int(body.get("udp_port", 14550)))
                else:
                    res = {"ok": False, "error": f"Unknown mode: {mode}"}
                self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/disconnect":
                hub.stop_source()
                self._send_json({"ok": True})
                return

            if path == "/api/control":
                res = hub.apply_control(body)
                self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/record":
                res = hub.toggle_recording(bool(body.get("active", False)))
                self._send_json(res)
                return

            if path == "/api/video/connect":
                raw_port = body.get("port")
                raw_meta = body.get("meta_port")
                res = hub.start_video(
                    mode=str(body.get("mode", "udp")),
                    port=int(raw_port) if raw_port not in (None, "") else None,
                    url=str(body.get("url", "")),
                    meta_port=int(raw_meta) if raw_meta not in (None, "") else None,
                )
                self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/video/disconnect":
                res = hub.stop_video()
                self._send_json(res)
                return

            if path == "/api/video/reload-config":
                cfg = hub.video.reload_repo_config()
                hub.broadcast_video_state()
                self._send_json({"ok": True, "repo_config": cfg, "video": hub.video.get_status()})
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    return TelemetryRequestHandler


def main() -> None:
    argp = argparse.ArgumentParser(description="UGV Ground Control Telemetry UI Server")
    argp.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    argp.add_argument("--port", type=int, default=8765, help="HTTP port (default: 8765)")
    argp.add_argument("--demo", action="store_true", help="Start immediately in Demo simulator mode")
    argp.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    argp.add_argument("--no-video", action="store_true", help="Do not auto-start UDP video listener on startup")
    argp.add_argument("--video-port", type=int, default=None, help="Override RPi5 video UDP port from vision_system/config.json")
    args = argp.parse_args()

    hub = TelemetryHub()
    if args.demo:
        hub.start_demo()
    if not args.no_video:
        vres = hub.video.start(mode="udp", port=args.video_port)
        vs = vres.get("video", {})
        rc = vs.get("repo_config", {})
        net = rc.get("network", {})
        vid = rc.get("video", {})
        if vres.get("ok"):
            print(
                f"[UGV Video] Listening UDP 0.0.0.0:{vs.get('listen_port')} "
                f"({vid.get('width')}x{vid.get('height')}@{vid.get('fps')} H.264/MPEG-TS, "
                f"META UDP :{vs.get('meta_port')}) | Mac LAN IP: {rc.get('local_ip')}"
            )
            if rc.get("ip_mismatch"):
                print(
                    f"[UGV Video] WARN: vision_system/config.json sends to {net.get('ip')}:{net.get('port')}, "
                    f"but this workstation IP is {rc.get('local_ip')}!"
                )
        else:
            print(f"[UGV Video] Auto-listen warning: {vres.get('error')}")

    server = ThreadingHTTPServer((args.host, args.port), make_handler(hub))
    url = f"http://{args.host}:{args.port}/"
    print(f"[UGV Telemetry UI] Listening on {url} (pyserial={'YES' if HAS_PYSERIAL else 'NO'} | core={NATIVE_CORE.version})")

    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[UGV Telemetry UI] Shutting down...")
    finally:
        hub.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
