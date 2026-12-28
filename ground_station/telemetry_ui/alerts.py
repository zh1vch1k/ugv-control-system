"""Debounced alert engine with hysteresis for UGV Ground Control Station."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from native_bridge import (
    ALERT_SPECS,
    NATIVE_CORE,
    UGV_ALERT_COUNT,
    UgvAlertContext,
    UgvAlertSnapshot,
)


@dataclass
class AlertRuleState:
    active: bool = False
    pending_since: float | None = None
    severity: str = "WARN"
    message: str = ""
    raised_ts: float = 0.0


@dataclass
class AlertEngine:
    """Evaluates telemetry health rules with debounce and hysteresis (C++20 accelerated when built)."""

    rules: dict[str, AlertRuleState] = field(default_factory=dict)
    _native_ctx: UgvAlertContext = field(default_factory=UgvAlertContext)

    def reset(self) -> None:
        self.rules.clear()
        if NATIVE_CORE.available:
            NATIVE_CORE.alerts_reset(self._native_ctx)

    def _eval_rule(
        self,
        code: str,
        severity: str,
        trigger_cond: bool,
        clear_cond: bool,
        debounce_s: float,
        message: str,
        now: float,
        events: list[str],
    ) -> None:
        st = self.rules.setdefault(code, AlertRuleState(severity=severity))

        if not st.active:
            if trigger_cond:
                if st.pending_since is None:
                    st.pending_since = now
                if now - st.pending_since >= debounce_s:
                    st.active = True
                    st.severity = severity
                    st.message = message
                    st.raised_ts = now
                    st.pending_since = None
                    events.append(f"[ALERT] {severity} {code}: {message}")
            else:
                st.pending_since = None
        else:
            st.severity = severity
            st.message = message
            if clear_cond and not trigger_cond:
                st.active = False
                st.pending_since = None
                events.append(f"[ALERT] CLEARED {code}")

    def evaluate(self, snapshot: dict[str, Any], now: float | None = None) -> tuple[list[dict[str, Any]], list[str]]:
        ts = now if now is not None else time.time()
        events: list[str] = []

        connected = bool(snapshot.get("connected"))
        last_rx = float(snapshot.get("last_rx_ts") or 0.0)
        age_s = (ts - last_rx) if (connected and last_rx > 0) else 0.0

        radio = snapshot.get("radio") or {}
        rssi = radio.get("rssi_dbm")
        snr = radio.get("snr_db")
        loss = radio.get("packet_loss_pct")
        fsm = str(radio.get("fsm") or "IDLE")

        power = snapshot.get("power") or {}
        volt = power.get("voltage_v")

        accel = snapshot.get("accel") or {}
        roll = abs(float(accel.get("roll_deg") or 0.0))
        pitch = abs(float(accel.get("pitch_deg") or 0.0))

        drive = snapshot.get("drive") or {}
        stall = bool(drive.get("stall_left") or drive.get("stall_right"))

        gps = snapshot.get("gps") or {}
        home = snapshot.get("home") or {}
        guidance = snapshot.get("guidance") or {}

        if NATIVE_CORE.available:
            fence_m = float(home.get("geofence_m") or 0.0)
            home_dist = float(home.get("dist_m") or 0.0)
            nsnap = UgvAlertSnapshot(
                now=ts,
                connected=1 if connected else 0,
                last_rx_ts=last_rx,
                fsm_is_failsafe=1 if fsm == "FAILSAFE" else 0,
                has_rssi=1 if rssi is not None else 0,
                rssi_dbm=float(rssi) if rssi is not None else 0.0,
                has_snr=1 if snr is not None else 0,
                snr_db=float(snr) if snr is not None else 0.0,
                has_loss=1 if loss is not None else 0,
                loss_pct=float(loss) if loss is not None else 0.0,
                has_volt=1 if volt is not None else 0,
                voltage_v=float(volt) if volt is not None else 0.0,
                abs_roll_deg=roll,
                abs_pitch_deg=pitch,
                stall=1 if stall else 0,
                is_route_plan=1 if guidance.get("mode") == "route_plan" else 0,
                gps_has_fix=1 if gps.get("fix") == "A" else 0,
                home_set=1 if home.get("set") else 0,
                geofence_m=fence_m,
                home_dist_m=home_dist,
            )
            res = NATIVE_CORE.alerts_evaluate(self._native_ctx, nsnap)
            messages = (
                f"Failsafe / Link timeout ({int(age_s * 1000)}ms)",
                f"Weak RF (RSSI:{rssi} SNR:{snr} LOSS:{loss}%)",
                f"Critical voltage ({volt:.2f}V)" if volt is not None else "Critical voltage",
                f"Low battery ({volt:.2f}V)" if volt is not None else "Low battery",
                f"Roll {roll:.1f}° / Pitch {pitch:.1f}°",
                "Track stall / zero encoder feedback under load",
                "No GNSS fix in ROUTE PLAN mode",
                f"Outside LoRa radius ({home_dist:.0f}m > {fence_m:.0f}m)",
            )
            active: list[dict[str, Any]] = []
            for idx in range(UGV_ALERT_COUNT):
                bit = 1 << idx
                code, sev = ALERT_SPECS[idx]
                if res.raised_mask & bit:
                    events.append(f"[ALERT] {sev} {code}: {messages[idx]}")
                if res.cleared_mask & bit:
                    events.append(f"[ALERT] CLEARED {code}")
                if res.active_mask & bit:
                    active.append(
                        {
                            "code": code,
                            "severity": sev,
                            "message": messages[idx],
                            "raised_ts": float(res.raised_ts[idx]),
                        }
                    )
            active.sort(key=lambda a: (0 if a["severity"] == "CRIT" else 1, a["code"]))
            return active, events

        # 1. Link Lost / Failsafe (> 400ms matches STM32 watchdog in ugv/Sources/main.cpp)
        link_trig = connected and (fsm == "FAILSAFE" or (last_rx > 0 and age_s > 0.45))
        link_clr = (not connected) or (fsm != "FAILSAFE" and age_s < 0.30)
        self._eval_rule(
            "LINK_LOST",
            "CRIT",
            link_trig,
            link_clr,
            debounce_s=0.4,
            message=f"Failsafe / Link timeout ({int(age_s * 1000)}ms)",
            now=ts,
            events=events,
        )

        # 2. RF Link Degraded (hysteresis: trigger -105 dBm / -5 dB / 15% loss; clear -100 / -2 / 10%)
        rf_trig = connected and (
            (rssi is not None and rssi < -105.0)
            or (snr is not None and snr < -5.0)
            or (loss is not None and loss > 15.0)
        )
        rf_clr = (not connected) or (
            (rssi is None or rssi >= -100.0)
            and (snr is None or snr >= -2.0)
            and (loss is None or loss <= 10.0)
        )
        self._eval_rule(
            "RF_DEGRADED",
            "WARN",
            rf_trig,
            rf_clr,
            debounce_s=1.2,
            message=f"Weak RF (RSSI:{rssi} SNR:{snr} LOSS:{loss}%)",
            now=ts,
            events=events,
        )

        # 3. Battery Critical (< 9.9V) and Low (< 10.8V) for 3S pack with hysteresis
        batt_crit_trig = volt is not None and volt < 9.9
        batt_crit_clr = volt is None or volt >= 10.3
        self._eval_rule(
            "BATT_CRIT",
            "CRIT",
            batt_crit_trig,
            batt_crit_clr,
            debounce_s=1.5,
            message=f"Critical voltage ({volt:.2f}V)" if volt is not None else "Critical voltage",
            now=ts,
            events=events,
        )

        batt_low_trig = volt is not None and 9.9 <= volt < 10.8
        batt_low_clr = volt is None or volt >= 11.2 or batt_crit_trig
        self._eval_rule(
            "BATT_LOW",
            "WARN",
            batt_low_trig,
            batt_low_clr,
            debounce_s=1.5,
            message=f"Low battery ({volt:.2f}V)" if volt is not None else "Low battery",
            now=ts,
            events=events,
        )

        # 4. Excessive Chassis Tilt (roll/pitch > 25 deg; clear <= 20 deg)
        tilt_trig = connected and (roll > 25.0 or pitch > 25.0)
        tilt_clr = (not connected) or (roll <= 20.0 and pitch <= 20.0)
        self._eval_rule(
            "HIGH_TILT",
            "WARN",
            tilt_trig,
            tilt_clr,
            debounce_s=1.0,
            message=f"Roll {roll:.1f}° / Pitch {pitch:.1f}°",
            now=ts,
            events=events,
        )

        # 5. Track Stall (high PWM without encoder pulses)
        self._eval_rule(
            "TRACK_STALL",
            "CRIT",
            connected and stall,
            (not connected) or (not stall),
            debounce_s=0.8,
            message="Track stall / zero encoder feedback under load",
            now=ts,
            events=events,
        )

        # 6. GPS No Fix while in autonomous route-plan mode
        gps_trig = connected and guidance.get("mode") == "route_plan" and gps.get("fix") != "A"
        gps_clr = (not connected) or guidance.get("mode") != "route_plan" or gps.get("fix") == "A"
        self._eval_rule(
            "GPS_NO_FIX",
            "WARN",
            gps_trig,
            gps_clr,
            debounce_s=1.5,
            message="No GNSS fix in ROUTE PLAN mode",
            now=ts,
            events=events,
        )

        # 7. Geofence / LoRa Range Ring Breach (hysteresis: clear inside 92% of fence radius)
        fence_m = float(home.get("geofence_m") or 0.0)
        home_dist = float(home.get("dist_m") or 0.0)
        geo_trig = connected and bool(home.get("set")) and fence_m > 0.0 and home_dist > fence_m
        geo_clr = (not connected) or (fence_m <= 0.0) or home_dist <= (fence_m * 0.92)
        self._eval_rule(
            "GEOFENCE",
            "WARN",
            geo_trig,
            geo_clr,
            debounce_s=0.6,
            message=f"Outside LoRa radius ({home_dist:.0f}m > {fence_m:.0f}m)",
            now=ts,
            events=events,
        )

        active = [
            {
                "code": code,
                "severity": st.severity,
                "message": st.message,
                "raised_ts": st.raised_ts,
            }
            for code, st in self.rules.items()
            if st.active
        ]
        # Sort CRIT before WARN
        active.sort(key=lambda a: (0 if a["severity"] == "CRIT" else 1, a["code"]))
        return active, events
