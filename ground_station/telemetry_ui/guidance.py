"""UGV kinematics simulator, manual arrow input, and Mission Planner point-guidance engine."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

from native_bridge import NATIVE_CORE, UgvGuidanceIn


EARTH_RADIUS_M = 6_371_000.0

# Matches DriveConfig in ugv/Sources/main.cpp
THROTTLE_DEADBAND = 6
STEERING_DEADBAND = 6
MIN_STARTING_PWM = 200
MAX_ARR = 999

VALID_ACTIONS = (
    "LORA_ON",
    "LORA_SILENT",
    "RPI_CAM_ON",
    "RPI_CAM_OFF",
    "PAYLOAD_DROP",
    "REC_START",
    "REC_STOP",
    "RTH_BACKTRACK",
)


def distance_bearing_m(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    """Return (distance_m, true_bearing_deg [0..360)) from point 1 to point 2."""
    if NATIVE_CORE.available:
        return NATIVE_CORE.distance_bearing(lat1, lon1, lat2, lon2)
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
    dist = 2.0 * EARTH_RADIUS_M * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))

    y = math.sin(d_lam) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(d_lam)
    brg = (math.degrees(math.atan2(y, x)) + 360.0) % 360.0
    return dist, brg


def wrap_angle_deg(angle: float) -> float:
    """Wrap angle error into [-180, +180)."""
    if NATIVE_CORE.available:
        return NATIVE_CORE.wrap_angle_deg(angle)
    return (angle + 180.0) % 360.0 - 180.0


def _expo(v: float) -> float:
    return 0.6 * (v ** 3) + 0.4 * v


def rfbp_to_tank_pwm(st_r_ax_y: int, st_r_ax_x: int) -> tuple[int, int]:
    """Mirror ugv/Sources/main.cpp command_task() skid-steer mixing for telemetry preview."""
    if NATIVE_CORE.available:
        return NATIVE_CORE.rfbp_to_tank_pwm(st_r_ax_y, st_r_ax_x)
    th = st_r_ax_y - 64
    st = st_r_ax_x - 64
    if abs(th) < THROTTLE_DEADBAND:
        th = 0
    if abs(st) < STEERING_DEADBAND:
        st = 0

    if th == 0 and st == 0:
        return 0, 0

    expo_th = _expo(th / 64.0)
    expo_st = _expo(st / 64.0)
    left = expo_th - expo_st
    right = expo_th + expo_st
    mag = max(abs(left), abs(right))
    if mag > 1.0:
        left /= mag
        right /= mag

    def to_pwm(power: float) -> int:
        if abs(power) < 0.02:
            return 0
        val = MIN_STARTING_PWM + int(abs(power) * (MAX_ARR - MIN_STARTING_PWM))
        return val if power >= 0 else -val

    return to_pwm(left), to_pwm(right)


def norm_to_rfbp(throttle: float, turn: float) -> tuple[int, int]:
    """Convert normalized throttle [-1..1] and turn [-1..1] to 7-bit RFBP axes [0..127]."""
    if NATIVE_CORE.available:
        return NATIVE_CORE.norm_to_rfbp(throttle, turn)
    th = max(-1.0, min(1.0, throttle))
    tn = max(-1.0, min(1.0, turn))
    ry = max(0, min(127, round((th + 1.0) * 0.5 * 127.0)))
    rx = max(0, min(127, round((tn + 1.0) * 0.5 * 127.0)))
    if abs(th) < 1e-3:
        ry = 64
    if abs(tn) < 1e-3:
        rx = 64
    return ry, rx


@dataclass
class MissionMilestone:
    """Single mission milestone with leg speed limit, dwell hold, and hardware trigger actions."""

    lat: float
    lon: float
    name: str = ""
    speed_kmh: float = 60.0
    hold_s: float = 0.0
    actions: list[str] = field(default_factory=list)
    reached: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "lat": self.lat,
            "lon": self.lon,
            "name": self.name,
            "speed_kmh": round(self.speed_kmh, 1),
            "hold_s": round(self.hold_s, 1),
            "actions": list(self.actions),
            "reached": self.reached,
        }


@dataclass
class DriveGuidanceController:
    """Manages Manual Arrow Sim (up to 200 km/h) and Milestone Mission Planner execution."""

    mode: str = "manual"  # "manual" | "route_plan"
    lat: float = 50.004200
    lon: float = 36.230400
    est_heading_deg: float = 0.0
    heading_locked: bool = False
    speed_mps: float = 0.0
    max_speed_mps: float = 55.6  # ~200.2 km/h top sim speed

    manual_fwd: float = 0.0
    manual_turn: float = 0.0

    milestones: list[MissionMilestone] = field(default_factory=list)
    active_wp_idx: int = 0
    auto_running: bool = False
    arrival_radius_m: float = 2.5
    hold_until_ts: float = 0.0
    hold_remaining_s: float = 0.0

    # Simulated onboard controllable hardware state triggered by milestones
    subsystems_state: dict[str, Any] = field(
        default_factory=lambda: {
            "lora_tx": True,
            "rpi_cam": False,
            "payload_dropped": False,
        }
    )
    pending_events: list[str] = field(default_factory=list)
    pending_rec_cmd: bool | None = None

    cmd_ry: int = 64
    cmd_rx: int = 64
    pwm_left: int = 0
    pwm_right: int = 0
    left_kmh: float = 0.0
    right_kmh: float = 0.0
    odometer_m: float = 0.0
    sim_fault: str = ""
    target_dist_m: float | None = None
    target_bearing_deg: float | None = None
    heading_error_deg: float | None = None
    status_text: str = "MANUAL IDLE"
    _last_step_ts: float = field(default_factory=time.time)

    @property
    def waypoints(self) -> list[tuple[float, float]]:
        return [(m.lat, m.lon) for m in self.milestones]

    def pop_events(self) -> list[str]:
        ev = list(self.pending_events)
        self.pending_events.clear()
        return ev

    def pop_rec_cmd(self) -> bool | None:
        cmd = self.pending_rec_cmd
        self.pending_rec_cmd = None
        return cmd

    def set_mode(self, mode: str) -> None:
        if mode not in ("manual", "route_plan"):
            return
        self.mode = mode
        if mode == "manual":
            self.auto_running = False
            self.hold_until_ts = 0.0
            self.hold_remaining_s = 0.0
            self.status_text = "MANUAL READY"
        else:
            self.manual_fwd = 0.0
            self.manual_turn = 0.0
            self.status_text = "MISSION STANDBY"

    def set_manual_drive(self, fwd: float, turn: float) -> None:
        self.manual_fwd = max(-1.0, min(1.0, float(fwd)))
        self.manual_turn = max(-1.0, min(1.0, float(turn)))
        if self.mode != "manual":
            self.set_mode("manual")

    def add_waypoint(
        self,
        lat: float,
        lon: float,
        name: str = "",
        speed_kmh: float = 80.0,
        hold_s: float = 0.0,
        actions: list[str] | None = None,
    ) -> MissionMilestone:
        idx = len(self.milestones) + 1
        clean_actions = [a for a in (actions or []) if a in VALID_ACTIONS]
        ms = MissionMilestone(
            lat=round(lat, 6),
            lon=round(lon, 6),
            name=name.strip() or f"MS-{idx}",
            speed_kmh=max(5.0, min(200.0, float(speed_kmh))),
            hold_s=max(0.0, min(300.0, float(hold_s))),
            actions=clean_actions,
        )
        self.milestones.append(ms)
        if self.active_wp_idx >= len(self.milestones):
            self.active_wp_idx = 0
        return ms

    def update_milestone(self, index: int, updates: dict[str, Any]) -> bool:
        if index < 0 or index >= len(self.milestones):
            return False
        ms = self.milestones[index]
        if "name" in updates:
            ms.name = str(updates["name"]).strip() or f"MS-{index + 1}"
        if "speed_kmh" in updates:
            ms.speed_kmh = max(5.0, min(200.0, float(updates["speed_kmh"])))
        if "hold_s" in updates:
            ms.hold_s = max(0.0, min(300.0, float(updates["hold_s"])))
        if "actions" in updates and isinstance(updates["actions"], list):
            ms.actions = [str(a) for a in updates["actions"] if str(a) in VALID_ACTIONS]
        return True

    def delete_milestone(self, index: int) -> bool:
        if index < 0 or index >= len(self.milestones):
            return False
        self.milestones.pop(index)
        if not self.milestones:
            self.clear_waypoints()
        elif self.active_wp_idx >= len(self.milestones):
            self.active_wp_idx = len(self.milestones) - 1
        return True

    def append_rth_backtrack(self, home_lat: float, home_lon: float) -> int:
        """Append reverse-order return milestones along the exact planned route back to HOME."""
        if not self.milestones:
            self.add_waypoint(home_lat, home_lon, name="HOME-RTH", speed_kmh=60.0, actions=["LORA_ON"])
            return 1

        # Backtrack through earlier milestones (excluding current endpoint) then HOME
        back_points = list(reversed(self.milestones[:-1]))
        added = 0
        for i, pt in enumerate(back_points, start=1):
            self.add_waypoint(
                pt.lat,
                pt.lon,
                name=f"RTH-{i}",
                speed_kmh=pt.speed_kmh,
                hold_s=0.0,
                actions=[],
            )
            added += 1

        self.add_waypoint(
            home_lat,
            home_lon,
            name="HOME-RTB",
            speed_kmh=40.0,
            hold_s=0.0,
            actions=["LORA_ON", "RPI_CAM_OFF", "REC_STOP"],
        )
        added += 1
        return added

    def clear_waypoints(self) -> None:
        self.milestones.clear()
        self.active_wp_idx = 0
        self.auto_running = False
        self.hold_until_ts = 0.0
        self.hold_remaining_s = 0.0
        self.target_dist_m = None
        self.target_bearing_deg = None
        self.heading_error_deg = None
        self.cmd_ry = 64
        self.cmd_rx = 64
        self.pwm_left = 0
        self.pwm_right = 0
        self.status_text = "MISSION CLEARED"

    def set_auto_running(self, running: bool) -> None:
        if running and not self.milestones:
            self.auto_running = False
            self.status_text = "NO MILESTONES"
            return
        if running:
            # If whole mission previously finished, restart from MS-1
            if all(m.reached for m in self.milestones):
                for m in self.milestones:
                    m.reached = False
                self.active_wp_idx = 0
            self.mode = "route_plan"
            self.auto_running = True
            self.status_text = "MISSION ACTIVE"
        else:
            self.auto_running = False
            self.hold_until_ts = 0.0
            self.hold_remaining_s = 0.0
            self.cmd_ry, self.cmd_rx = 64, 64
            self.pwm_left, self.pwm_right = 0, 0
            self.status_text = "MISSION PAUSED"

    def _execute_milestone_actions(self, ms: MissionMilestone, home_coords: tuple[float, float] | None) -> None:
        if not ms.actions:
            self.pending_events.append(f"[MISSION] REACHED {ms.name}")
            return

        executed: list[str] = []
        for act in ms.actions:
            if act == "LORA_ON":
                self.subsystems_state["lora_tx"] = True
                executed.append("LORA_TX=ON")
            elif act == "LORA_SILENT":
                self.subsystems_state["lora_tx"] = False
                executed.append("LORA_TX=EMCON_SILENT")
            elif act == "RPI_CAM_ON":
                self.subsystems_state["rpi_cam"] = True
                executed.append("RPI5+CAM=PWR_ON")
            elif act == "RPI_CAM_OFF":
                self.subsystems_state["rpi_cam"] = False
                executed.append("RPI5+CAM=SLEEP")
            elif act == "PAYLOAD_DROP":
                self.subsystems_state["payload_dropped"] = True
                executed.append("TIM2_PAYLOAD=RELEASED")
            elif act == "REC_START":
                self.pending_rec_cmd = True
                executed.append("BLACKBOX=REC_ON")
            elif act == "REC_STOP":
                self.pending_rec_cmd = False
                executed.append("BLACKBOX=REC_OFF")
            elif act == "RTH_BACKTRACK" and home_coords is not None:
                n = self.append_rth_backtrack(home_coords[0], home_coords[1])
                executed.append(f"RTH_BACKTRACK(+{n}_WPT)")

        self.pending_events.append(f"[MISSION] REACHED {ms.name} -> EXEC: {', '.join(executed)}")

    def step(
        self,
        sim_physics: bool = True,
        now: float | None = None,
        home_coords: tuple[float, float] | None = None,
    ) -> dict[str, Any]:
        """Advance guidance calculation (accelerated by C++20 libugv_gcs_core when compiled)."""
        ts = now if now is not None else time.time()
        dt = max(0.02, min(0.5, ts - self._last_step_ts))
        self._last_step_ts = ts

        if NATIVE_CORE.available:
            return self._step_native(sim_physics, ts, dt, home_coords)

        throttle_cmd = 0.0
        turn_cmd = 0.0
        leg_max_mps = self.max_speed_mps

        active_ms: MissionMilestone | None = None
        if self.milestones and self.active_wp_idx < len(self.milestones):
            active_ms = self.milestones[self.active_wp_idx]
            dist, brg = distance_bearing_m(self.lat, self.lon, active_ms.lat, active_ms.lon)
            self.target_dist_m = round(dist, 1)
            self.target_bearing_deg = round(brg, 1)
            self.heading_error_deg = round(wrap_angle_deg(brg - self.est_heading_deg), 1)
            leg_max_mps = min(self.max_speed_mps, active_ms.speed_kmh / 3.6)
        else:
            self.target_dist_m = None
            self.target_bearing_deg = None
            self.heading_error_deg = None

        if self.mode == "manual":
            throttle_cmd = self.manual_fwd
            turn_cmd = self.manual_turn
            if abs(throttle_cmd) > 0.05 or abs(turn_cmd) > 0.05:
                self.status_text = f"MANUAL ({throttle_cmd:+.1f}, {turn_cmd:+.1f})"
            else:
                self.status_text = "MANUAL IDLE"

        elif self.mode == "route_plan":
            if self.auto_running and active_ms is not None and self.target_dist_m is not None and self.heading_error_deg is not None:
                if self.hold_until_ts > 0.0:
                    rem = self.hold_until_ts - ts
                    if rem > 0.0:
                        self.hold_remaining_s = round(rem, 1)
                        self.status_text = f"HOLD {active_ms.name} ({self.hold_remaining_s:.1f}s)"
                    else:
                        self.hold_until_ts = 0.0
                        self.hold_remaining_s = 0.0
                        self._advance_after_milestone()
                elif self.target_dist_m <= self.arrival_radius_m:
                    if not active_ms.reached:
                        active_ms.reached = True
                        self._execute_milestone_actions(active_ms, home_coords)
                    if active_ms.hold_s > 0.0:
                        self.hold_until_ts = ts + active_ms.hold_s
                        self.hold_remaining_s = active_ms.hold_s
                        self.status_text = f"HOLD {active_ms.name} ({active_ms.hold_s:.1f}s)"
                    else:
                        self._advance_after_milestone()
                else:
                    err = self.heading_error_deg
                    turn_cmd = max(-1.0, min(1.0, err / 40.0))
                    # Pivot in place if heading error > 50 deg to avoid wide orbiting
                    if abs(err) > 50.0:
                        throttle_cmd = 0.0
                    else:
                        align = max(0.0, math.cos(math.radians(err)))
                        # Speed-proportional braking ramp so 200 km/h slows cleanly without overshooting
                        brake_dist = max(12.0, leg_max_mps * 1.4)
                        dist_scale = min(1.0, max(0.08, self.target_dist_m / brake_dist))
                        throttle_cmd = dist_scale * align
                    self.status_text = f"AUTO -> {active_ms.name} ({self.target_dist_m:.0f}m @ {active_ms.speed_kmh:.0f}km/h)"
            else:
                if not self.milestones:
                    self.status_text = "CLICK MAP TO ADD MILESTONES"

        self.cmd_ry, self.cmd_rx = norm_to_rfbp(throttle_cmd, turn_cmd)
        self.pwm_left, self.pwm_right = rfbp_to_tank_pwm(self.cmd_ry, 127 - self.cmd_rx if turn_cmd != 0 else 64)

        if sim_physics:
            max_yaw_dps = 150.0
            if self.sim_fault == "stall":
                self.speed_mps = 0.0
                self.left_kmh = 0.0
                self.right_kmh = 0.0
            else:
                active_max_mps = leg_max_mps if (self.mode == "route_plan" and self.auto_running) else self.max_speed_mps
                self.speed_mps = throttle_cmd * active_max_mps

                # Prevent overshooting a waypoint on a single simulation tick at 200 km/h
                if (
                    self.mode == "route_plan"
                    and self.auto_running
                    and self.target_dist_m is not None
                    and self.speed_mps > 0.0
                    and (self.speed_mps * dt) > self.target_dist_m
                ):
                    self.speed_mps = self.target_dist_m / dt

                left_mps = max(-active_max_mps, min(active_max_mps, (throttle_cmd + turn_cmd * 0.45) * active_max_mps))
                right_mps = max(-active_max_mps, min(active_max_mps, (throttle_cmd - turn_cmd * 0.45) * active_max_mps))
                self.left_kmh = round(left_mps * 3.6, 1)
                self.right_kmh = round(right_mps * 3.6, 1)

                if abs(turn_cmd) > 0.01:
                    yaw_step = turn_cmd * max_yaw_dps * dt
                    # Clamp auto-guidance yaw step so heading locks smoothly without twitching back and forth
                    if self.mode == "route_plan" and self.auto_running and self.heading_error_deg is not None:
                        if abs(yaw_step) > abs(self.heading_error_deg):
                            yaw_step = self.heading_error_deg
                    self.est_heading_deg = (self.est_heading_deg + yaw_step) % 360.0

                if abs(self.speed_mps) > 0.05:
                    self.heading_locked = True
                    rad = math.radians(self.est_heading_deg)
                    step_dist = abs(self.speed_mps) * dt
                    self.odometer_m = round(self.odometer_m + step_dist, 1)
                    d_north = self.speed_mps * math.cos(rad) * dt
                    d_east = self.speed_mps * math.sin(rad) * dt
                    self.lat += math.degrees(d_north / EARTH_RADIUS_M)
                    self.lon += math.degrees(d_east / (EARTH_RADIUS_M * math.cos(math.radians(self.lat))))

        return self.to_dict()

    def _step_native(
        self,
        sim_physics: bool,
        ts: float,
        dt: float,
        home_coords: tuple[float, float] | None,
    ) -> dict[str, Any]:
        active_ms: MissionMilestone | None = (
            self.milestones[self.active_wp_idx]
            if (self.milestones and self.active_wp_idx < len(self.milestones))
            else None
        )

        holding = False
        if self.mode == "route_plan" and self.auto_running and active_ms is not None and self.hold_until_ts > 0.0:
            rem = self.hold_until_ts - ts
            if rem > 0.0:
                holding = True
                self.hold_remaining_s = round(rem, 1)
                self.status_text = f"HOLD {active_ms.name} ({self.hold_remaining_s:.1f}s)"
            else:
                self.hold_until_ts = 0.0
                self.hold_remaining_s = 0.0
                self._advance_after_milestone()
                active_ms = (
                    self.milestones[self.active_wp_idx]
                    if (self.milestones and self.active_wp_idx < len(self.milestones))
                    else None
                )

        gin = UgvGuidanceIn(
            mode=0 if self.mode == "manual" else 1,
            auto_running=1 if self.auto_running else 0,
            sim_physics=1 if sim_physics else 0,
            fault_stall=1 if self.sim_fault == "stall" else 0,
            has_target=1 if active_ms is not None else 0,
            holding=1 if holding else 0,
            dt=dt,
            lat=self.lat,
            lon=self.lon,
            est_heading_deg=self.est_heading_deg,
            heading_locked=1 if self.heading_locked else 0,
            max_speed_mps=self.max_speed_mps,
            odometer_m=self.odometer_m,
            manual_fwd=self.manual_fwd,
            manual_turn=self.manual_turn,
            target_lat=active_ms.lat if active_ms is not None else 0.0,
            target_lon=active_ms.lon if active_ms is not None else 0.0,
            leg_speed_kmh=active_ms.speed_kmh if active_ms is not None else 80.0,
            arrival_radius_m=self.arrival_radius_m,
        )
        gout = NATIVE_CORE.guidance_step(gin)

        self.lat = float(gout.lat)
        self.lon = float(gout.lon)
        self.est_heading_deg = float(gout.est_heading_deg)
        self.heading_locked = bool(gout.heading_locked)
        self.speed_mps = float(gout.speed_mps)
        self.left_kmh = float(gout.left_kmh)
        self.right_kmh = float(gout.right_kmh)
        self.odometer_m = float(gout.odometer_m)
        self.cmd_ry = int(gout.cmd_ry)
        self.cmd_rx = int(gout.cmd_rx)
        self.pwm_left = int(gout.pwm_left)
        self.pwm_right = int(gout.pwm_right)

        if gout.has_target_metrics:
            self.target_dist_m = float(gout.target_dist_m)
            self.target_bearing_deg = float(gout.target_bearing_deg)
            self.heading_error_deg = float(gout.heading_error_deg)
        else:
            self.target_dist_m = None
            self.target_bearing_deg = None
            self.heading_error_deg = None

        if self.mode == "manual":
            if abs(gout.throttle_cmd) > 0.05 or abs(gout.turn_cmd) > 0.05:
                self.status_text = f"MANUAL ({gout.throttle_cmd:+.1f}, {gout.turn_cmd:+.1f})"
            else:
                self.status_text = "MANUAL IDLE"
        elif self.mode == "route_plan":
            if self.auto_running and active_ms is not None and not holding:
                if gout.reached_target:
                    if not active_ms.reached:
                        active_ms.reached = True
                        self._execute_milestone_actions(active_ms, home_coords)
                    if active_ms.hold_s > 0.0:
                        self.hold_until_ts = ts + active_ms.hold_s
                        self.hold_remaining_s = active_ms.hold_s
                        self.status_text = f"HOLD {active_ms.name} ({active_ms.hold_s:.1f}s)"
                    else:
                        self._advance_after_milestone()
                elif self.target_dist_m is not None:
                    self.status_text = (
                        f"AUTO -> {active_ms.name} ({self.target_dist_m:.0f}m @ {active_ms.speed_kmh:.0f}km/h)"
                    )
            elif not self.milestones:
                self.status_text = "CLICK MAP TO ADD MILESTONES"

        return self.to_dict()

    def _advance_after_milestone(self) -> None:
        if self.active_wp_idx + 1 < len(self.milestones):
            self.active_wp_idx += 1
            nxt = self.milestones[self.active_wp_idx]
            self.status_text = f"NEXT -> {nxt.name}"
        else:
            self.auto_running = False
            self.status_text = "MISSION COMPLETE"

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "auto_running": self.auto_running,
            "heading_locked": self.heading_locked,
            "est_heading_deg": round(self.est_heading_deg, 1),
            "manual_fwd": round(self.manual_fwd, 2),
            "manual_turn": round(self.manual_turn, 2),
            "cmd_ry": self.cmd_ry,
            "cmd_rx": self.cmd_rx,
            "pwm_left": self.pwm_left,
            "pwm_right": self.pwm_right,
            "left_kmh": self.left_kmh,
            "right_kmh": self.right_kmh,
            "odometer_m": self.odometer_m,
            "sim_fault": self.sim_fault,
            "hold_remaining_s": self.hold_remaining_s,
            "subsystems_state": dict(self.subsystems_state),
            "waypoints": [[m.lat, m.lon] for m in self.milestones],
            "milestones": [m.to_dict() for m in self.milestones],
            "active_wp_idx": self.active_wp_idx,
            "target_dist_m": self.target_dist_m,
            "target_bearing_deg": self.target_bearing_deg,
            "heading_error_deg": self.heading_error_deg,
            "status_text": self.status_text,
        }
