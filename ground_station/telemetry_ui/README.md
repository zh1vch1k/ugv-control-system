# UGV-C2 // Ground Control Station (C++20 Core + Web UI)

Кроссплатформенная станция управления, телеметрии и видеоконтроля для НРК на базе `STM32H562` + `ESP32-C6` + `Raspberry Pi 5 (Hailo-8)` с нативным **C++20 ядром** (`-O3`, LTO) и оптимизированным Military C2 веб-интерфейсом.

## Архитектура

- **Нативное C++20 ядро ([native/](native/)):**
  - `telemetry_parser.cpp` — zero-allocation `std::string_view` парсер телеметрии STM32/NMEA-0183 (`std::from_chars`, XOR checksum, Roll/Pitch `atan2`/`hypot`, Haversine).
  - `guidance_engine.cpp` — закон управления до точки (до 200 км/ч), кинематика гусеничного шасси, микшер RFBP -> PWM (`STM32H562` mirror).
  - `alert_engine.cpp` — детерминированный конечный автомат безопасности (8 правил с дебаунсом и гистерезисом, без аллокаций).
  - `signal_stats.cpp` — однопроходный расчёт статистики Welford (min/max/avg/stddev/jitter).
  - Подключается к Python через `ctypes` ([native_bridge.py](native_bridge.py)) с автоматическим fallback на чистый Python, если библиотека не собрана.
- **Видеоканал `CAM0` и Hailo-8 (`rpi5-vision-pipeline` `0dec5db`):**
  - Автоматически подтягивает параметры из `vision_system/config.json` (`640x360@30`, `UDP :1221`, `pkt_size=1316`, `META :1222`, `stereo :5000/:5001`) и `mediamtx.yml`.
  - Декодирует **UDP MPEG-TS (H.264)**, **RTSP / SRT** (MediaMTX) или **`TEST PATTERN`** через системный `ffmpeg` в MJPEG (`/api/video`, `/api/video/snapshot`).
  - Принимает JSON-метаданные **Hailo-8** на **UDP `:1222`** (`fps`, `infer_ms`, `task`, `center_depth`, `cam0_fps`/`cam1_fps`, `tracks` + `bbox`), поддерживает векторный оверлей **`BBOX`**, дальномер **`RNG`** по `SCDepthV3` и детекцию режима **`FALLBACK`** (`"ТРАНСЛЯЦИИ НЕТ"`).
- **Отдельное окно статуса устройств (`DEVICES`):**
  - Единая матрица состояния: **RPi5 Vision Pipeline & Hailo-8 NPU**, **STM32H562 POST (14 модулей) + шина датчиков**, **GCS & C++20 Native Core** (вызовы, латентность в мкс, статус FFmpeg/Gamepad/REC/JS).
- **Оптимизации JS-рендеринга ([static/app.js](static/app.js)):**
  - Кольцевые буферы на `Float64Array` (`TypedRingBuffer`, `O(1)`, без `Array.shift()`).
  - Коалесцирующий планировщик `requestAnimationFrame` с битовой маской грязных секций.
  - DOM Diff-кеш (`WeakMap`) + инкрементальный append-only лог-консоль (`DocumentFragment`).
  - Кеширование HiDPI `<canvas>` контекстов с ресайзом только в `ResizeObserver`.

## Сборка C++20 ядра

```bash
cmake -S native -B native/build -DCMAKE_BUILD_TYPE=Release
cmake --build native/build -j
./native/build/ugv_core_bench
```

## Запуск

Из корня `ugv-control-system`:

```bash
ground_station/controller_reader/.venv/bin/python ground_station/telemetry_ui/server.py --demo
```

Или напрямую через системный Python:

```bash
python3 server.py --demo
```

### Отправка видео и метаданных с Raspberry Pi 5 на Mac

Узнай LAN IP рабочей станции (показывается в терминале при старте и в окне `DEVICES` / `CAM0 -> SRC`):

```bash
# Стрим H.264 MPEG-TS на рабочую станцию:
./build/streamer --daemon --config config.json --output "udp://<HOST_IP>:1221?pkt_size=1316"

# Метаданные Hailo-8 (треки + bbox + глубина) на рабочую станцию:
./build/vision_pipeline_cpp --daemon --config config.json --meta-ip <HOST_IP> --meta-port 1222
```

По умолчанию интерфейс доступен на `http://127.0.0.1:8765/`.
