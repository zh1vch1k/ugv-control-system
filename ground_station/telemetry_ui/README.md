# UGV-C2 // Ground Control Station (C++20 Core + Web UI)

Cross-platform Ground Control Station for telemetry, mission planning, chassis control, and live optical/AI monitoring of an Unmanned Ground Vehicle (`STM32H562` + `ESP32-C6` + `Raspberry Pi 5 / Hailo-8`), backed by a native **C++20 core** (`-O3`, LTO) and a high-density Military C2 web UI.

## Architecture

- **Native C++20 Core ([native/](native/)):**
  - `telemetry_parser.cpp` — zero-allocation `std::string_view` parser for STM32 diagnostics and NMEA-0183 sentences (`std::from_chars`, single-pass XOR checksum, gravity-referenced Roll/Pitch via `atan2`/`hypot`, and Haversine distance/bearing).
  - `guidance_engine.cpp` — autonomous point-to-point guidance law (up to 200 km/h simulation speed), tracked differential-drive kinematics, and an exact mirror of the `STM32H562` RFBP-to-PWM skid-steer mixer (`deadband`, cubic `expo`, `PWM 200..999`).
  - `alert_engine.cpp` — deterministic, allocation-free safety watchdog FSM (8 rules with debounce and hysteresis returning bitmasks).
  - `signal_stats.cpp` — single-pass Welford rolling statistics (`min`, `max`, `avg`, `stddev`, `jitter`).
  - Loaded from Python via `ctypes` ([native_bridge.py](native_bridge.py)) with automatic pure-Python fallback if the shared library has not been built yet.
- **Optical Feed `CAM0` & Hailo-8 Vision Integration (`rpi5-vision-pipeline`):**
  - Automatically reads stream and AI settings from `vision_system/config.json` (`640x360@30`, `UDP :1221`, `pkt_size=1316`, `META :1222`, `stereo :5000/:5001`) and `vision_system/mediamtx.yml`.
  - Decodes **UDP MPEG-TS (H.264)**, **RTSP / SRT** (MediaMTX), or a built-in **`TEST PATTERN`** via system `ffmpeg` into low-latency MJPEG (`/api/video`, `/api/video/snapshot`).
  - Receives per-frame **Hailo-8** JSON metadata over **UDP `:1222`** (`fps`, `infer_ms`, `task`, `center_depth`, `cam0_fps`/`cam1_fps`, `tracks` + `bbox`), providing a toggleable vector **`BBOX`** canvas overlay, an **`SCDepthV3`** center-reticle rangefinder (`RNG`), and daemon **`FALLBACK`** ("NO STREAM") detection.
- **Dedicated Device & System Health Matrix (`DEVICES`):**
  - Unified hardware status window covering: **RPi5 Vision Pipeline & Hailo-8 NPU**, **STM32H562 POST (14 modules) & chassis sensor bus**, and **GCS Engine & C++20 Native Core** (call counters, execution latency in `µs`, FFmpeg, Gamepad, Black-Box Recorder, and JS DOM diff-skip metrics).
- **Frontend JS Performance Optimizations ([static/app.js](static/app.js)):**
  - `Float64Array`-backed circular ring buffers (`TypedRingBuffer`, `O(1)` push without `Array.shift()` or GC churn).
  - Coalesced `requestAnimationFrame` scheduler using dirty-section bitmasks.
  - `WeakMap` DOM diff-cache (`setText` / `setClass`) and incremental append-only log console (`DocumentFragment`).
  - Cached HiDPI `<canvas>` slots (`CanvasSlot`) that resize backing stores only inside `ResizeObserver`.

## Building the C++20 Core

```bash
cmake -S native -B native/build -DCMAKE_BUILD_TYPE=Release
cmake --build native/build -j
./native/build/ugv_core_bench
```

## Running the Ground Control Station

From the `ugv-control-system` repository root (with `pyserial` support from the `controller_reader` venv):

```bash
ground_station/controller_reader/.venv/bin/python ground_station/telemetry_ui/server.py --demo
```

Or directly with system Python (`DEMO`, `UDP`, and `ffmpeg` video modes require only the Python standard library):

```bash
python3 server.py --demo
```

### Streaming Video and Hailo-8 Metadata from Raspberry Pi 5

Check the workstation LAN IP printed in the terminal on startup (also displayed in `DEVICES` and `CAM0 -> SRC`), then update `network.ip` / `metadata.ip` in `config.json` on the Raspberry Pi 5 or pass CLI overrides:

```bash
# H.264 MPEG-TS video stream to the Ground Control Station:
./build/streamer --daemon --config config.json --output "udp://<HOST_IP>:1221?pkt_size=1316"

# Hailo-8 JSON metadata (tracks, bounding boxes, depth) to the Ground Control Station:
./build/vision_pipeline_cpp --daemon --config config.json --meta-ip <HOST_IP> --meta-port 1222
```

By default, the web interface is served at `http://127.0.0.1:8765/`.
