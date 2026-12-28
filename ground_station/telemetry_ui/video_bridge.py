"""Live RPi5 Vision Pipeline Video (H.264 MPEG-TS / RTSP / SRT) & UDP JSON Metadata Bridge.

Reads stream parameters directly from ``vision_system/config.json`` (synced with
https://github.com/zh1vch1k/rpi5-vision-pipeline) and transcodes incoming H.264
video via system ``ffmpeg`` into low-latency multipart MJPEG frames for the
Ground Control Station web UI, while simultaneously receiving per-frame Hailo-8
detection/segmentation/depth JSON metadata on UDP (default port 1222).
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlparse


REPO_ROOT = Path(__file__).resolve().parents[2]
VISION_CONFIG_PATH = REPO_ROOT / "vision_system" / "config.json"
MEDIAMTX_CONFIG_PATH = REPO_ROOT / "vision_system" / "mediamtx.yml"

DEFAULT_VISION_CONFIG: dict[str, Any] = {
    "config_found": False,
    "config_path": str(VISION_CONFIG_PATH),
    "network": {
        "ip": "192.168.1.118",
        "port": 1221,
        "output_url": "",
        "pkt_size": 1316,
        "bitrate_kbps": 1500,
        "max_bitrate_kbps": 2000,
        "bufsize_kbps": 1000,
    },
    "video": {
        "width": 640,
        "height": 360,
        "channels": 3,
        "fps": 30,
    },
    "stereo": {
        "enabled": True,
        "port0": 5000,
        "port1": 5001,
        "stream_eye": "left",
    },
    "yolo": {
        "backend": "auto",
        "task": "seg",
        "enable_depth": True,
    },
    "metadata": {
        "enabled": True,
        "ip": "127.0.0.1",
        "port": 1222,
    },
    "mediamtx": {
        "present": False,
        "rtsp_port": 8554,
        "webrtc_port": 8889,
        "srt_port": 8890,
        "path": "rpi5",
    },
}


def detect_local_ip() -> str:
    """Return this workstation's primary LAN IPv4 address without sending packets."""
    for target in (("192.168.1.1", 80), ("8.8.8.8", 80)):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(target)
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            continue
        finally:
            sock.close()
    return "127.0.0.1"


def load_vision_repo_config(config_path: Path = VISION_CONFIG_PATH) -> dict[str, Any]:
    """Load stream/vision configuration from vision_system/config.json with safe defaults."""
    cfg = json.loads(json.dumps(DEFAULT_VISION_CONFIG))
    cfg["config_path"] = str(config_path)
    cfg["mediamtx"]["present"] = MEDIAMTX_CONFIG_PATH.is_file()

    if config_path.is_file():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            cfg["config_found"] = True
            net = raw.get("network") or {}
            cfg["network"]["ip"] = str(net.get("ip", cfg["network"]["ip"]))
            try:
                cfg["network"]["port"] = int(net.get("port", cfg["network"]["port"]))
            except (TypeError, ValueError):
                pass
            cfg["network"]["output_url"] = str(net.get("output_url", "") or "")
            for k in ("pkt_size", "bitrate_kbps", "max_bitrate_kbps", "bufsize_kbps"):
                if k in net:
                    cfg["network"][k] = int(net[k])

            vid = raw.get("video") or {}
            for k in ("width", "height", "channels", "fps"):
                if k in vid:
                    cfg["video"][k] = int(vid[k])

            st = raw.get("stereo") or {}
            if "enabled" in st:
                cfg["stereo"]["enabled"] = bool(st["enabled"])
            if "port0" in st:
                cfg["stereo"]["port0"] = int(st["port0"])
            if "port1" in st:
                cfg["stereo"]["port1"] = int(st["port1"])
            if "stream_eye" in st:
                cfg["stereo"]["stream_eye"] = str(st["stream_eye"])

            yolo = raw.get("yolo") or {}
            if "backend" in yolo:
                cfg["yolo"]["backend"] = str(yolo["backend"])
            if "task" in yolo:
                cfg["yolo"]["task"] = str(yolo["task"])
            if "enable_depth" in yolo:
                cfg["yolo"]["enable_depth"] = bool(yolo["enable_depth"])

            meta = raw.get("metadata") or {}
            if "enabled" in meta:
                cfg["metadata"]["enabled"] = bool(meta["enabled"])
            if "ip" in meta:
                cfg["metadata"]["ip"] = str(meta["ip"])
            if "port" in meta:
                cfg["metadata"]["port"] = int(meta["port"])
        except Exception as exc:
            cfg["parse_error"] = str(exc)

    local_ip = detect_local_ip()
    target_ip = cfg["network"]["ip"]
    meta_ip = cfg["metadata"]["ip"]
    cfg["local_ip"] = local_ip
    cfg["ip_mismatch"] = bool(
        not cfg["network"]["output_url"]
        and target_ip
        and local_ip
        and target_ip not in (local_ip, "0.0.0.0", "127.0.0.1", "localhost")
    )
    cfg["meta_ip_local_only"] = bool(
        cfg["metadata"]["enabled"] and meta_ip in ("127.0.0.1", "localhost")
    )
    return cfg


def _extract_udp_port(url: str) -> int | None:
    parsed = urlparse(url)
    if parsed.scheme.lower() != "udp":
        return None
    if parsed.port is not None and 1 <= parsed.port <= 65535:
        return int(parsed.port)
    return None


class VideoBridge:
    """Receives RPi5 H.264 MPEG-TS / RTSP / SRT video and UDP Hailo-8 JSON metadata."""

    BOUNDARY = "ugvframe"
    STALE_SECONDS = 3.0

    def __init__(self, on_status_change: Callable[[], None] | None = None) -> None:
        self._lock = threading.Lock()
        self._frame_cond = threading.Condition(self._lock)
        self._on_status_change = on_status_change

        self.ffmpeg_bin: str | None = shutil.which("ffmpeg")
        self.repo_config: dict[str, Any] = load_vision_repo_config()

        self._running = False
        self._stop_event = threading.Event()
        self._mode = "off"  # off | udp | url | test
        self._listen_port = int(self.repo_config["network"]["port"])
        self._meta_port = int(self.repo_config["metadata"]["port"])
        self._source_url = f"udp://0.0.0.0:{self._listen_port}"
        self._session_id = 0
        self._last_error = ""

        self._latest_jpeg: bytes | None = None
        self._frame_seq = 0
        self._frames_rx = 0
        self._last_frame_ts = 0.0
        self._frame_times: deque[float] = deque(maxlen=45)

        self._udp_packets = 0
        self._udp_bytes_window: deque[tuple[float, int]] = deque(maxlen=300)
        self._sender_ip = ""
        self._last_udp_ts = 0.0

        self._udp_sock: socket.socket | None = None
        self._meta_sock: socket.socket | None = None
        self._ffmpeg_proc: subprocess.Popen[bytes] | None = None
        self._video_thread: threading.Thread | None = None
        self._meta_thread: threading.Thread | None = None
        self._last_reported_state = "STANDBY"

        self._meta: dict[str, Any] = self._empty_meta()

    @staticmethod
    def _empty_meta() -> dict[str, Any]:
        return {
            "packets": 0,
            "sender_ip": "",
            "updated_ts": 0.0,
            "frame_id": None,
            "stream_active": None,
            "fps": None,
            "infer_ms": None,
            "backend": "",
            "task": "",
            "center_depth": None,
            "cam0_fps": None,
            "cam1_fps": None,
            "tracks": [],
            "error": "",
        }

    def reload_repo_config(self) -> dict[str, Any]:
        cfg = load_vision_repo_config()
        with self._lock:
            self.repo_config = cfg
        return cfg

    def active_udp_ports(self) -> set[int]:
        with self._lock:
            if not self._running:
                return set()
            ports: set[int] = set()
            if self._mode == "udp" and self._listen_port > 0:
                ports.add(self._listen_port)
            if self._meta_sock is not None and self._meta_port > 0:
                ports.add(self._meta_port)
            return ports

    def start(
        self,
        mode: str = "udp",
        port: int | None = None,
        url: str = "",
        meta_port: int | None = None,
    ) -> dict[str, Any]:
        """Start receiving video (mode: 'udp' | 'url' | 'test') and UDP JSON metadata."""
        self.stop()
        self.reload_repo_config()
        self.ffmpeg_bin = shutil.which("ffmpeg")

        if not self.ffmpeg_bin:
            with self._lock:
                self._last_error = "ffmpeg not found in PATH (install via: brew install ffmpeg)"
                self._mode = "off"
                self._running = False
            self._emit_status_change()
            return {"ok": False, "error": self._last_error, "video": self.get_status()}

        req_mode = str(mode or "udp").strip().lower()
        req_url = str(url or "").strip()
        if req_mode == "url" and req_url:
            udp_port_from_url = _extract_udp_port(req_url)
            if udp_port_from_url is not None:
                req_mode = "udp"
                port = udp_port_from_url

        if req_mode not in ("udp", "url", "test"):
            return {"ok": False, "error": f"Unknown video mode: {req_mode}"}

        listen_port = int(port) if port is not None else int(self.repo_config["network"]["port"])
        if req_mode == "udp" and not (1 <= listen_port <= 65535):
            return {"ok": False, "error": f"Invalid video UDP port: {listen_port}"}

        if req_mode == "url" and not req_url:
            return {"ok": False, "error": "Stream URL is required (e.g. rtsp://<rpi5-ip>:8554/rpi5)"}

        m_port = int(meta_port) if meta_port is not None else int(self.repo_config["metadata"]["port"])

        udp_sock: socket.socket | None = None
        if req_mode == "udp":
            udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
            except OSError:
                pass
            try:
                udp_sock.bind(("0.0.0.0", listen_port))
            except OSError as exc:
                udp_sock.close()
                err = f"Cannot bind video UDP 0.0.0.0:{listen_port}: {exc}"
                with self._lock:
                    self._last_error = err
                    self._running = False
                    self._mode = "off"
                self._emit_status_change()
                return {"ok": False, "error": err, "video": self.get_status()}
            udp_sock.settimeout(0.4)

        meta_sock: socket.socket | None = None
        meta_err = ""
        if m_port > 0 and m_port != listen_port:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("0.0.0.0", m_port))
                s.settimeout(0.4)
                meta_sock = s
            except OSError as exc:
                s.close()
                meta_err = f"Metadata UDP :{m_port} bind skipped ({exc})"

        self._stop_event.clear()
        with self._lock:
            self._running = True
            self._mode = req_mode
            self._listen_port = listen_port
            self._meta_port = m_port
            self._session_id += 1
            self._last_error = ""
            self._latest_jpeg = None
            self._frames_rx = 0
            self._last_frame_ts = 0.0
            self._frame_times.clear()
            self._udp_packets = 0
            self._udp_bytes_window.clear()
            self._sender_ip = ""
            self._last_udp_ts = 0.0
            self._udp_sock = udp_sock
            self._meta_sock = meta_sock
            self._meta = self._empty_meta()
            self._meta["error"] = meta_err
            if req_mode == "udp":
                self._source_url = f"udp://0.0.0.0:{listen_port}"
            elif req_mode == "test":
                v = self.repo_config["video"]
                self._source_url = f"test://lavfi ({v['width']}x{v['height']}@{v['fps']})"
            else:
                self._source_url = req_url
            self._last_reported_state = "WAITING"

        if req_mode == "udp":
            self._video_thread = threading.Thread(
                target=self._run_udp_bridge, args=(udp_sock,), daemon=True, name="video-udp-bridge"
            )
        elif req_mode == "test":
            self._video_thread = threading.Thread(
                target=self._run_direct_ffmpeg, args=(self._build_test_cmd(),), daemon=True, name="video-test-gen"
            )
        else:
            self._video_thread = threading.Thread(
                target=self._run_direct_ffmpeg, args=(self._build_url_cmd(req_url),), daemon=True, name="video-url-bridge"
            )
        self._video_thread.start()

        if meta_sock is not None:
            self._meta_thread = threading.Thread(
                target=self._run_meta_listener, args=(meta_sock,), daemon=True, name="vision-meta-udp"
            )
            self._meta_thread.start()

        self._emit_status_change()
        return {"ok": True, "video": self.get_status()}

    def stop(self) -> dict[str, Any]:
        """Stop video decoding, close UDP sockets, and release FFmpeg cleanly."""
        self._stop_event.set()
        with self._lock:
            udp_sock = self._udp_sock
            meta_sock = self._meta_sock
            proc = self._ffmpeg_proc
            self._udp_sock = None
            self._meta_sock = None
            self._ffmpeg_proc = None

        for sock in (udp_sock, meta_sock):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

        self._terminate_proc(proc)

        for th in (self._video_thread, self._meta_thread):
            if th is not None and th.is_alive() and th is not threading.current_thread():
                th.join(timeout=1.5)
        self._video_thread = None
        self._meta_thread = None

        with self._frame_cond:
            self._running = False
            self._mode = "off"
            self._latest_jpeg = None
            self._frame_times.clear()
            self._udp_bytes_window.clear()
            self._last_reported_state = "STANDBY"
            self._frame_cond.notify_all()

        self._emit_status_change()
        return {"ok": True, "video": self.get_status()}

    def _emit_status_change(self) -> None:
        if self._on_status_change is not None:
            try:
                self._on_status_change()
            except Exception:
                pass

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen[bytes] | None) -> None:
        if proc is None:
            return
        try:
            if proc.stdin:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=0.5)
        except OSError:
            pass

    def _build_mpegts_pipe_cmd(self) -> list[str]:
        assert self.ffmpeg_bin is not None
        return [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-fflags",
            "nobuffer+discardcorrupt",
            "-flags",
            "low_delay",
            "-analyzeduration",
            "200000",
            "-probesize",
            "131072",
            "-f",
            "mpegts",
            "-i",
            "pipe:0",
            "-an",
            "-sn",
            "-c:v",
            "mjpeg",
            "-q:v",
            "5",
            "-f",
            "mpjpeg",
            "-boundary_tag",
            self.BOUNDARY,
            "pipe:1",
        ]

    def _build_url_cmd(self, url: str) -> list[str]:
        assert self.ffmpeg_bin is not None
        cmd = [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-fflags",
            "nobuffer+discardcorrupt",
            "-flags",
            "low_delay",
        ]
        if url.lower().startswith("rtsp://"):
            cmd += ["-rtsp_transport", "tcp"]
        cmd += [
            "-i",
            url,
            "-an",
            "-sn",
            "-c:v",
            "mjpeg",
            "-q:v",
            "5",
            "-f",
            "mpjpeg",
            "-boundary_tag",
            self.BOUNDARY,
            "pipe:1",
        ]
        return cmd

    def _build_test_cmd(self) -> list[str]:
        assert self.ffmpeg_bin is not None
        v = self.repo_config["video"]
        w = int(v.get("width", 640))
        h = int(v.get("height", 360))
        fps = max(5, min(60, int(v.get("fps", 30))))
        return [
            self.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-re",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={w}x{h}:rate={fps}",
            "-an",
            "-c:v",
            "mjpeg",
            "-q:v",
            "5",
            "-f",
            "mpjpeg",
            "-boundary_tag",
            self.BOUNDARY,
            "pipe:1",
        ]

    def _publish_frame(self, jpg: bytes) -> None:
        now = time.time()
        notify_transition = False
        with self._frame_cond:
            self._latest_jpeg = jpg
            self._frame_seq += 1
            self._frames_rx += 1
            self._last_frame_ts = now
            self._frame_times.append(now)
            if self._last_reported_state != "LIVE":
                self._last_reported_state = "LIVE"
                notify_transition = True
            self._frame_cond.notify_all()
        if notify_transition:
            self._emit_status_change()

    def _drain_mpjpeg_stdout(self, proc: subprocess.Popen[bytes]) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        while not self._stop_event.is_set():
            line = stdout.readline()
            if not line:
                break
            if line.lower().startswith(b"content-length:"):
                try:
                    clen = int(line.split(b":", 1)[1].strip())
                except ValueError:
                    continue
                if clen <= 0 or clen > 4 * 1024 * 1024:
                    continue
                # Consume headers until empty line
                while True:
                    hdr = stdout.readline()
                    if hdr in (b"\r\n", b"\n", b""):
                        break
                jpg = stdout.read(clen)
                if len(jpg) == clen and jpg.startswith(b"\xff\xd8"):
                    self._publish_frame(jpg)

    def _drain_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        stderr = proc.stderr
        if stderr is None:
            return
        try:
            for raw in stderr:
                line = raw.decode("utf-8", errors="replace").strip()
                if line and not self._stop_event.is_set():
                    with self._lock:
                        self._last_error = line[:180]
        except OSError:
            pass

    def _spawn_pipe_decoder(self) -> tuple[subprocess.Popen[bytes], threading.Thread]:
        proc = subprocess.Popen(
            self._build_mpegts_pipe_cmd(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        with self._lock:
            self._ffmpeg_proc = proc
        reader = threading.Thread(
            target=self._drain_mpjpeg_stdout, args=(proc,), daemon=True, name="video-mjpeg-reader"
        )
        reader.start()
        threading.Thread(
            target=self._drain_stderr, args=(proc,), daemon=True, name="video-ffmpeg-stderr"
        ).start()
        return proc, reader

    def _run_udp_bridge(self, sock: socket.socket) -> None:
        proc: subprocess.Popen[bytes] | None = None
        reader: threading.Thread | None = None
        try:
            while not self._stop_event.is_set():
                try:
                    packet, addr = sock.recvfrom(65535)
                except socket.timeout:
                    now = time.time()
                    if proc is not None and self._last_udp_ts > 0 and (now - self._last_udp_ts) > self.STALE_SECONDS:
                        self._terminate_proc(proc)
                        if reader is not None:
                            reader.join(timeout=0.5)
                        proc = None
                        reader = None
                        with self._lock:
                            self._ffmpeg_proc = None
                            if self._last_reported_state != "STALE":
                                self._last_reported_state = "STALE"
                        self._emit_status_change()
                    continue
                except OSError:
                    break

                if not packet:
                    continue

                now = time.time()
                with self._lock:
                    self._udp_packets += 1
                    self._sender_ip = addr[0]
                    self._last_udp_ts = now
                    self._udp_bytes_window.append((now, len(packet)))
                    cutoff = now - 2.0
                    while self._udp_bytes_window and self._udp_bytes_window[0][0] < cutoff:
                        self._udp_bytes_window.popleft()

                if proc is None or proc.poll() is not None or proc.stdin is None:
                    self._terminate_proc(proc)
                    proc, reader = self._spawn_pipe_decoder()

                try:
                    assert proc.stdin is not None
                    proc.stdin.write(packet)
                except (BrokenPipeError, OSError):
                    self._terminate_proc(proc)
                    proc = None
                    reader = None
        finally:
            self._terminate_proc(proc)
            try:
                sock.close()
            except OSError:
                pass

    def _run_direct_ffmpeg(self, cmd: list[str]) -> None:
        while not self._stop_event.is_set():
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            with self._lock:
                self._ffmpeg_proc = proc
            err_th = threading.Thread(
                target=self._drain_stderr, args=(proc,), daemon=True, name="video-ffmpeg-stderr"
            )
            err_th.start()
            self._drain_mpjpeg_stdout(proc)
            self._terminate_proc(proc)
            err_th.join(timeout=0.5)
            with self._lock:
                self._ffmpeg_proc = None
            if self._stop_event.is_set():
                break
            self._emit_status_change()
            self._stop_event.wait(1.5)

    def _run_meta_listener(self, sock: socket.socket) -> None:
        try:
            while not self._stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data:
                    continue
                try:
                    obj = json.loads(data.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                raw_tracks = obj.get("tracks")
                tracks: list[dict[str, Any]] = []
                if isinstance(raw_tracks, list):
                    for t in raw_tracks[:20]:
                        if isinstance(t, dict):
                            raw_bbox = t.get("bbox")
                            bbox = None
                            if isinstance(raw_bbox, list) and len(raw_bbox) == 4:
                                try:
                                    bbox = [round(float(v), 1) for v in raw_bbox]
                                except (TypeError, ValueError):
                                    bbox = None
                            tracks.append(
                                {
                                    "id": t.get("id"),
                                    "cls": t.get("cls"),
                                    "label": str(t.get("label", "obj")),
                                    "conf": round(float(t.get("conf", 0.0)), 2),
                                    "bbox": bbox,
                                    "depth": round(float(t["depth"]), 2) if t.get("depth") is not None else None,
                                    "has_mask": bool(t.get("has_mask", False)),
                                }
                            )
                with self._lock:
                    self._meta.update(
                        {
                            "packets": int(self._meta.get("packets", 0)) + 1,
                            "sender_ip": addr[0],
                            "updated_ts": time.time(),
                            "frame_id": obj.get("frame_id"),
                            "stream_active": obj.get("stream_active"),
                            "fps": round(float(obj["fps"]), 1) if obj.get("fps") is not None else None,
                            "infer_ms": round(float(obj["infer_ms"]), 1) if obj.get("infer_ms") is not None else None,
                            "backend": str(obj.get("backend", "")),
                            "task": str(obj.get("task", "")),
                            "center_depth": (
                                round(float(obj["center_depth"]), 2)
                                if obj.get("center_depth") is not None
                                else None
                            ),
                            "cam0_fps": round(float(obj["cam0_fps"]), 1) if obj.get("cam0_fps") is not None else None,
                            "cam1_fps": round(float(obj["cam1_fps"]), 1) if obj.get("cam1_fps") is not None else None,
                            "tracks": tracks,
                        }
                    )
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def get_latest_jpeg(self) -> bytes | None:
        with self._lock:
            return self._latest_jpeg

    def iter_mjpeg_frames(self) -> Iterator[bytes]:
        """Yield fresh JPEG frames as they arrive for HTTP multipart MJPEG streaming."""
        last_seq = -1
        while True:
            with self._frame_cond:
                if not self._running:
                    return
                if self._frame_seq == last_seq or self._latest_jpeg is None:
                    self._frame_cond.wait(timeout=0.5)
                    if not self._running:
                        return
                if self._latest_jpeg is None or self._frame_seq == last_seq:
                    continue
                last_seq = self._frame_seq
                frame = self._latest_jpeg
            yield frame

    def get_status(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            if not self._running:
                status = "ERROR" if self._last_error else "STANDBY"
            elif self._frames_rx == 0:
                status = "WAITING"
            elif (now - self._last_frame_ts) <= self.STALE_SECONDS:
                status = "LIVE"
            else:
                status = "STALE"

            # Rolling decoded FPS over last 2 seconds
            recent = [t for t in self._frame_times if (now - t) <= 2.0]
            if len(recent) >= 2:
                span = max(0.2, recent[-1] - recent[0])
                fps_rx = round((len(recent) - 1) / span, 1)
            elif len(recent) == 1 and status == "LIVE":
                fps_rx = 1.0
            else:
                fps_rx = 0.0

            # Rolling incoming UDP bitrate (kbps) over last 2 seconds
            bytes_recent = [(ts, sz) for ts, sz in self._udp_bytes_window if (now - ts) <= 2.0]
            if len(bytes_recent) >= 2:
                bspan = max(0.2, bytes_recent[-1][0] - bytes_recent[0][0])
                total_b = sum(sz for _, sz in bytes_recent)
                kbps_rx = round((total_b * 8.0) / 1000.0 / bspan, 0)
            else:
                kbps_rx = 0.0

            meta = dict(self._meta)
            meta["active"] = bool(meta["updated_ts"] and (now - float(meta["updated_ts"])) <= self.STALE_SECONDS)

            return {
                "running": self._running,
                "mode": self._mode,
                "status": status,
                "session_id": self._session_id,
                "listen_port": self._listen_port,
                "meta_port": self._meta_port,
                "source_url": self._source_url,
                "ffmpeg_available": bool(self.ffmpeg_bin),
                "width": int(self.repo_config["video"]["width"]),
                "height": int(self.repo_config["video"]["height"]),
                "target_fps": int(self.repo_config["video"]["fps"]),
                "fps_rx": fps_rx,
                "kbps_rx": kbps_rx,
                "frames_rx": self._frames_rx,
                "udp_packets": self._udp_packets,
                "sender_ip": self._sender_ip,
                "last_frame_ts": self._last_frame_ts,
                "last_error": self._last_error,
                "repo_config": self.repo_config,
                "meta": meta,
            }
