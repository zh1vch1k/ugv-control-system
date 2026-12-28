"""Synthetic UGV telemetry generator matching STM32H562 USART6, Encoders, INA219 & LoRa RF metrics."""

from __future__ import annotations

import json
import math
import time
from typing import Iterator

from guidance import DriveGuidanceController


BOOT_POST_LINES = [
    "====================================================================",
    "             UGV CHASSIS PERIPHERAL SELF-TEST (MSP)                 ",
    "====================================================================",
    "[ OK ] Clock System    : HSI 250 MHz (Core: 250000000 Hz)",
    "[ OK ] Timebase (TIM6) : 1000 Hz Tick (measured: 10 ms/10ms)",
    "[ OK ] LEDs Subsystem  : Board LED (PB2) + RGB (PE2..PE4)",
    "[ OK ] Axis3 PWM (TIM2): 4 kHz, 4 Channels (PA0, PA1, PB10, PC4)",
    "[ OK ] Left PWM  (TIM4): 4 kHz, 4 Channels (PB6, PB7, PB8, PB9)",
    "[ OK ] Right PWM (TIM3): 4 kHz, 4 Channels (PA6, PA7, PB0, PB1)",
    "[ OK ] Radar UART (US1): 256000 8N1 (PA9 TX, PA10 RX)",
    "[ OK ] Radio UART (US2): 115200 8N1 (PA2 TX, PA3 RX)",
    "[ OK ] GPS UART   (U4) : 115200 8N1 (PC10 TX, PC11 RX)",
    "[ OK ] Logger UART(US6): 115200 8N1 (PC6 TX, PC7 RX)",
    "[ OK ] I2C3 Bus        : 100 kHz (PA8 SCL, PC9 SDA)",
    "[ OK ] IMU Sensor (LSM) : Found at 0x6A, ID=0x69 | X:18 Y:-12 Z:16380",
    "[ OK ] Wheel Encoders  : Left (PE15)=1, Right (PE14)=1",
    "[ OK ] DMA Controller  : GPDMA1 Clock & Channel Ready",
    "--------------------------------------------------------------------",
    "STATUS: >>> ALL SUBSYSTEMS FULLY OPERATIONAL <<<",
    "====================================================================",
]


def _nmea_checksum(body: str) -> str:
    csum = 0
    for ch in body:
        csum ^= ord(ch)
    return f"{csum:02X}"


def _format_nmea_deg(value: float, is_lon: bool) -> str:
    abs_v = abs(value)
    deg = int(abs_v)
    minutes = (abs_v - deg) * 60.0
    width = 3 if is_lon else 2
    return f"{deg:0{width}d}{minutes:07.4f}"


def demo_stream(guidance: DriveGuidanceController, get_home_coords=None) -> Iterator[list[str]]:
    """Yield batches of realistic telemetry lines driven by interactive UGV guidance/sim."""
    yield list(BOOT_POST_LINES)

    tick = 0
    prev_ry, prev_rx = 64, 64

    while True:
        t = tick * 0.20
        home_coords = get_home_coords() if get_home_coords is not None else None
        g_state = guidance.step(sim_physics=True, home_coords=home_coords)
        fault = guidance.sim_fault
        sub_hw = g_state.get("subsystems_state") or {}

        # IMU reflects motion + slope/roll tilt (or injected tilt fault)
        moving = abs(guidance.speed_mps) > 0.05 or abs(guidance.cmd_rx - 64) > 6
        vib = 380.0 if moving else 35.0
        tilt_roll_rad = math.radians(31.0 if fault == "tilt" else (3.5 * math.sin(t * 0.4) + (guidance.cmd_rx - 64) * 0.08))
        tilt_pitch_rad = math.radians(14.0 if fault == "tilt" else (2.2 * math.cos(t * 0.3) - (guidance.cmd_ry - 64) * 0.06))
        g_lsb = 16384.0
        ax = int(-g_lsb * math.sin(tilt_pitch_rad) + vib * math.sin(t * 2.1))
        ay = int(g_lsb * math.sin(tilt_roll_rad) * math.cos(tilt_pitch_rad) + vib * 0.7 * math.cos(t * 1.7))
        az = int(g_lsb * math.cos(tilt_roll_rad) * math.cos(tilt_pitch_rad) + (160.0 if moving else 20.0) * math.sin(t * 2.4))

        # RFBP/LoRa link metrics (or injected RF drop fault)
        fade = max(0.0, math.sin(t * 0.14)) ** 3
        if fault == "rf_drop":
            rssi = round(-111.5 - 2.5 * math.sin(t), 1)
            snr = round(-8.5 + 1.0 * math.cos(t), 1)
            latency_ms = round(310.0 + 35.0 * abs(math.sin(t)), 1)
            loss_pct = round(24.0 + 4.0 * abs(math.sin(t)), 1)
            fsm = "FAILSAFE"
        else:
            rssi = round(-68.0 - 24.0 * fade - 4.0 * math.sin(t * 1.3), 1)
            snr = round(9.2 - 11.5 * fade + 1.4 * math.cos(t * 0.9), 1)
            latency_ms = round(118.0 + 36.0 * fade + 11.0 * abs(math.sin(t * 1.7)), 1)
            loss_pct = round(0.4 + 6.5 * fade, 1)
            fsm = "ACTIVE" if sub_hw.get("lora_tx", True) else "SILENT"

        seq_num = tick & 0xFF
        stall_flag = 1 if fault == "stall" else 0

        lines = [
            f"[ACCEL] X:{ax:6d}  Y:{ay:6d}  Z:{az:6d}",
            f"[RADIO] RSSI:{rssi:.1f} SNR:{snr:.1f} LAT:{latency_ms:.1f}ms FSM:{fsm} LOSS:{loss_pct:.1f}% SEQ:{seq_num}",
            f"[ENC] L:{guidance.left_kmh:.1f} R:{guidance.right_kmh:.1f} ODO:{guidance.odometer_m:.1f} STALL:{stall_flag}",
        ]
        lines.extend(guidance.pop_events())

        if (guidance.cmd_ry, guidance.cmd_rx) != (prev_ry, prev_rx) or (moving and tick % 4 == 0):
            prev_ry, prev_rx = guidance.cmd_ry, guidance.cmd_rx
            lines.append(
                f"[CMD] MODE:{g_state['mode'].upper()} RY:{g_state['cmd_ry']} RX:{g_state['cmd_rx']} "
                f"PWM_L:{g_state['pwm_left']} PWM_R:{g_state['pwm_right']}"
            )

        if tick % 2 == 0:
            speed_knots = abs(guidance.speed_mps) * 1.94384
            utc = time.strftime("%H%M%S", time.gmtime())

            rmc_body = (
                f"GNRMC,{utc}.00,A,{_format_nmea_deg(guidance.lat, False)},N,"
                f"{_format_nmea_deg(guidance.lon, True)},E,{speed_knots:.2f},{guidance.est_heading_deg:.1f},211226,,,A"
            )
            gga_body = (
                f"GNGGA,{utc}.00,{_format_nmea_deg(guidance.lat, False)},N,"
                f"{_format_nmea_deg(guidance.lon, True)},E,1,09,1.1,152.4,M,18.2,M,,"
            )
            lines.append(f"${rmc_body}*{_nmea_checksum(rmc_body)}")
            lines.append(f"${gga_body}*{_nmea_checksum(gga_body)}")

            base_i = 1.1 + 5.2 * abs(guidance.speed_mps / max(1.0, guidance.max_speed_mps))
            if sub_hw.get("rpi_cam"):
                base_i += 1.4  # Raspberry Pi 5 + camera active power draw
            if fault == "stall":
                base_i = 9.5
            voltage = 10.35 if fault == "low_batt" else round(12.2 - 0.35 * (base_i / 6.0), 2)
            current = round(base_i + 0.15 * abs(math.cos(t * 0.5)), 2)
            lines.append(
                json.dumps(
                    {
                        "power": {
                            "voltage_v": voltage,
                            "current_a": current,
                            "power_w": round(voltage * current, 1),
                            "simulated": True,
                        },
                        "radio": {
                            "rssi_dbm": rssi,
                            "snr_db": snr,
                            "latency_ms": latency_ms,
                            "fsm": fsm,
                            "packet_loss_pct": loss_pct,
                            "seq_num": seq_num,
                            "link_mode": "DEMO / LORA SIM",
                        },
                    }
                )
            )

        tick += 1
        yield lines
