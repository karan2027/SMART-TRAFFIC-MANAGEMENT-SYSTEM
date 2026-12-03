"""
RESEARCH / DEMO ADVISORY SIGNAL CONTROLLER ONLY.
Outputs recommended virtual signal states (GREEN / YELLOW / RED).
Never connected to real traffic-light hardware.
"""

import time
import logging
from typing import Dict, Any, Optional, List

logger = logging.getLogger("AdaptiveController")

ADVISORY_WARNING = "Recommended virtual signal only. Not connected to real traffic-light hardware."


class AdaptiveSignalController:
    """
    Adaptive Multi-Approach Intersection Signal Controller.
    Supports any number of approaches (N >= 1), custom phase groupings
    (default N+S / E+W non-conflicting phases when group_opposing=True),
    Webster/proportional green allocation, starvation prevention,
    emergency preemption, pedestrian/animal safety holds, and stream fail-safe mode.
    """

    def __init__(
        self,
        min_green: int = 15,
        max_green: int = 75,
        yellow_time: int = 4,
        all_red_time: int = 2,
        target_cycle: int = 120,
        saturation_flow_rate_vph: float = 1800.0,
        lost_time_per_phase: float = 3.0,
        approaches: Optional[List[str]] = None,
        phases: Optional[List[List[str]]] = None,
        group_opposing: bool = False,
        max_red_wait: int = 120,
        fail_safe_fixed_green: int = 20,
        standalone: bool = False
    ):
        self.min_green = int(min_green)
        self.max_green = max(self.min_green, int(max_green))
        self.yellow_time = int(yellow_time)
        self.all_red_time = int(all_red_time)
        self.target_cycle = int(target_cycle)
        self.saturation_flow_rate = float(saturation_flow_rate_vph)
        self.lost_time_per_phase = float(lost_time_per_phase)
        self.max_red_wait = int(max_red_wait)
        self.fail_safe_fixed_green = max(self.min_green, min(self.max_green, int(fail_safe_fixed_green)))
        self.standalone = bool(standalone)

        raw_approaches = approaches if approaches else ["NORTH", "SOUTH", "EAST", "WEST"]
        self.directions: List[str] = [str(a).upper() for a in raw_approaches]
        self.group_opposing = bool(group_opposing)
        self.phases: List[List[str]] = self._build_phases(self.directions, phases, self.group_opposing)

        # State Machine Variables
        self.active_phase_idx = 0
        self.active_approaches: List[str] = list(self.phases[0]) if self.phases else []
        self.active_direction: str = self.active_approaches[0] if self.active_approaches else ""

        if self.standalone or len(self.directions) <= 1:
            self.phase_state = "ADVISORY_MONITORING"
            self.current_phase_duration = 0
        else:
            self.phase_state = "GREEN_ACTIVE"
            self.current_phase_duration = self.min_green

        now = time.time()
        self.current_phase_start = now
        self.cycle_count = 0

        # Track last green timestamp per approach for anti-starvation
        self.last_green_at: Dict[str, float] = {d: now for d in self.directions}
        for d in self.active_approaches:
            self.last_green_at[d] = now

        # Current allocated green times per approach & per phase
        self.allocated_green: Dict[str, int] = {d: self.min_green for d in self.directions}
        self.phase_green_times: List[int] = [self.min_green for _ in self.phases]

        # Emergency Pre-emption State
        self.emergency_active = False
        self.emergency_approach: Optional[str] = None
        self.emergency_vehicle_type: Optional[str] = None
        self.emergency_started_at: Optional[float] = None
        self.emergency_last_seen_at: Optional[float] = None
        self.interrupted_direction: Optional[str] = None
        self.interrupted_phase_idx: Optional[int] = None
        self.interrupted_remaining: int = 0

        # Safety holds / fail-safe metadata
        self.pedestrian_extended_this_phase = False
        self.hazard_active = False
        self.hazard_reason: Optional[str] = None
        self.fail_safe_mode = False
        self.last_reason_map: Dict[str, str] = {}
        self.last_telemetry: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _build_phases(
        directions: List[str],
        custom_phases: Optional[List[List[str]]],
        group_opposing: bool
    ) -> List[List[str]]:
        if not directions:
            return []
        if custom_phases:
            phases = []
            assigned = set()
            for grp in custom_phases:
                clean = [str(a).upper() for a in grp if str(a).upper() in directions]
                if clean:
                    phases.append(clean)
                    assigned.update(clean)
            for d in directions:
                if d not in assigned:
                    phases.append([d])
            return phases

        if group_opposing:
            phases = []
            assigned = set()
            ns = [d for d in ["NORTH", "SOUTH"] if d in directions]
            ew = [d for d in ["EAST", "WEST"] if d in directions]
            if ns:
                phases.append(ns)
                assigned.update(ns)
            if ew:
                phases.append(ew)
                assigned.update(ew)
            for d in directions:
                if d not in assigned:
                    phases.append([d])
            return phases

        return [[d] for d in directions]

    def update_topology(
        self,
        approaches: List[str],
        phases: Optional[List[List[str]]] = None,
        group_opposing: Optional[bool] = None,
        standalone: bool = False
    ):
        """Dynamically updates controller approaches when streams are added or removed."""
        new_dirs = [str(a).upper() for a in approaches]
        if group_opposing is not None:
            self.group_opposing = bool(group_opposing)
        self.standalone = bool(standalone)
        new_phases = self._build_phases(new_dirs, phases, self.group_opposing)
        if new_dirs == self.directions and new_phases == self.phases:
            return

        now = time.time()
        self.directions = new_dirs
        self.phases = new_phases
        for d in self.directions:
            self.last_green_at.setdefault(d, now)
            self.allocated_green.setdefault(d, self.min_green)

        self.active_phase_idx = 0
        self.active_approaches = list(self.phases[0]) if self.phases else []
        self.active_direction = self.active_approaches[0] if self.active_approaches else ""
        self.phase_green_times = [self.min_green for _ in self.phases]

        if self.standalone or len(self.directions) <= 1:
            self.phase_state = "ADVISORY_MONITORING"
            self.current_phase_duration = 0
        else:
            self.phase_state = "GREEN_ACTIVE"
            self.current_phase_duration = self.min_green
        self.current_phase_start = now

    @staticmethod
    def _is_stream_healthy(data: Dict[str, Any]) -> bool:
        st = str(data.get("streamStatus", "LIVE")).upper()
        return st not in ("OFFLINE", "STALLED", "STOPPED")

    def calculate_webster_allocations(self, approach_telemetry: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        """
        Calculates optimal cycle length and allocated green duration per approach and per phase
        using Webster's Method adapted for real-time queue length & arrival rates.
        Ignores untrusted metrics from OFFLINE/STALLED streams and substitutes fixed-time shares.
        """
        if not self.directions:
            return {
                "optimalCycleSeconds": 0,
                "totalSaturationRatio": 0.0,
                "allocatedGreenSeconds": {},
                "queueCounts": {}
            }

        queue_counts: Dict[str, int] = {}
        y_ratios: Dict[str, float] = {}
        healthy_flags: Dict[str, bool] = {}

        num_phases = max(1, len(self.phases))
        total_lost_time = num_phases * self.lost_time_per_phase

        for d in self.directions:
            data = approach_telemetry.get(d, {})
            healthy = self._is_stream_healthy(data)
            healthy_flags[d] = healthy

            if healthy:
                q_count = max(0, int(data.get("queueCount", data.get("activeVehicles", 0))))
                flow = max(0.0, float(data.get("flowRateVph", 0.0)))
            else:
                # Fail-safe: do not trust stale/offline counts; use neutral demand
                q_count = 0
                flow = 0.0

            queue_counts[d] = q_count
            effective_flow = flow if flow > 0 else (q_count * 150.0)
            y_i = effective_flow / self.saturation_flow_rate
            y_ratios[d] = max(0.05, y_i)

        total_y = sum(y_ratios.values())
        clamped_y = min(0.85, max(0.20, total_y))

        co = (1.5 * total_lost_time + 5.0) / (1.0 - clamped_y)
        optimal_cycle = int(round(min(180, max(30, co))))

        available_green = optimal_cycle - (num_phases * (self.yellow_time + self.all_red_time))
        available_green = max(num_phases * self.min_green, available_green)

        # Compute per-approach weights
        weights: Dict[str, float] = {}
        for d in self.directions:
            if not healthy_flags[d]:
                weights[d] = 1.0
            else:
                weights[d] = (0.6 * (queue_counts[d] + 1)) + (0.4 * (y_ratios[d] * 100.0))

        total_weight = sum(weights.values())
        allocations: Dict[str, int] = {}
        for d in self.directions:
            if not healthy_flags[d]:
                allocations[d] = self.fail_safe_fixed_green
            else:
                ratio = weights[d] / total_weight if total_weight > 0 else (1.0 / len(self.directions))
                green_time = int(round(ratio * available_green))
                allocations[d] = max(self.min_green, min(self.max_green, green_time))

        # Phase green = max allocated green among approaches in that phase
        phase_greens: List[int] = []
        for grp in self.phases:
            if all(not healthy_flags.get(a, True) for a in grp):
                pg = self.fail_safe_fixed_green
            else:
                pg = max(allocations.get(a, self.min_green) for a in grp)
            phase_greens.append(max(self.min_green, min(self.max_green, pg)))

        self.allocated_green = allocations
        self.phase_green_times = phase_greens

        return {
            "optimalCycleSeconds": optimal_cycle,
            "totalSaturationRatio": round(total_y, 3),
            "allocatedGreenSeconds": allocations,
            "phaseGreenSeconds": phase_greens,
            "queueCounts": queue_counts
        }

    def _find_phase_for_approach(self, approach: str) -> int:
        app = approach.upper()
        for idx, grp in enumerate(self.phases):
            if app in grp:
                return idx
        return 0

    def trigger_emergency_preemption(
        self,
        approach: str,
        vehicle_type: str = "AMBULANCE",
        corridor_duration: int = 45
    ) -> Dict[str, Any]:
        """
        Activates Priority Emergency Pre-emption on designated approach.
        """
        app = approach.upper()
        if app not in self.directions:
            raise ValueError(f"Invalid approach: {approach}. Allowed: {self.directions}")

        if self.standalone or len(self.directions) <= 1:
            self.emergency_active = True
            self.emergency_approach = app
            self.emergency_vehicle_type = vehicle_type
            self.emergency_started_at = time.time()
            self.emergency_last_seen_at = time.time()
            return self.get_current_signal_states()

        logger.warning(f"EMERGENCY PRE-EMPTION TRIGGERED on approach {app} for {vehicle_type}!")
        now = time.time()

        self.emergency_active = True
        self.emergency_approach = app
        self.emergency_vehicle_type = vehicle_type
        self.emergency_started_at = now
        self.emergency_last_seen_at = now

        if app in self.active_approaches and self.phase_state in ["GREEN_ACTIVE", "EMERGENCY_GREEN_CORRIDOR"]:
            self.phase_state = "EMERGENCY_GREEN_CORRIDOR"
            self.current_phase_duration = corridor_duration
            self.current_phase_start = now
            logger.info(f"Approach {app} already GREEN. Extended emergency green corridor for {corridor_duration}s.")
        else:
            self.interrupted_direction = self.active_direction
            self.interrupted_phase_idx = self.active_phase_idx
            elapsed = now - self.current_phase_start
            self.interrupted_remaining = max(5, int(round(self.current_phase_duration - elapsed)))

            self.phase_state = "EMERGENCY_YELLOW_CLEARANCE"
            self.current_phase_duration = min(3.0, float(self.yellow_time)) if self.yellow_time > 0 else 3.0
            self.current_phase_start = now
            logger.info(f"Halting {self.interrupted_direction} via EMERGENCY_YELLOW_CLEARANCE before granting {app} Green Corridor.")

        return self.get_current_signal_states()

    def clear_emergency_preemption(self) -> Dict[str, Any]:
        """Clears emergency pre-emption and smoothly resumes normal cycle via ALL_RED clearance."""
        logger.info("Emergency pre-emption cleared. Resuming adaptive signal cycle.")
        now = time.time()
        self.emergency_active = False
        self.emergency_approach = None
        self.emergency_vehicle_type = None
        self.emergency_started_at = None
        self.emergency_last_seen_at = None

        if self.standalone or len(self.directions) <= 1:
            self.phase_state = "ADVISORY_MONITORING"
            self.current_phase_duration = 0
            self.current_phase_start = now
            return self.get_current_signal_states()

        self.phase_state = "ALL_RED_CLEARANCE"
        self.current_phase_duration = self.all_red_time
        self.current_phase_start = now
        return self.get_current_signal_states()

    def _select_next_phase(self, now: float, telemetry: Dict[str, Dict[str, Any]]) -> int:
        if self.interrupted_phase_idx is not None and 0 <= self.interrupted_phase_idx < len(self.phases):
            idx = self.interrupted_phase_idx
            self.interrupted_phase_idx = None
            return idx

        # Anti-starvation check: any non-active phase waiting > max_red_wait with vehicles present?
        starving_candidates = []
        for idx, grp in enumerate(self.phases):
            if idx == self.active_phase_idx:
                continue
            for app in grp:
                data = telemetry.get(app, {})
                waiting = int(data.get("queueCount", data.get("activeVehicles", 0))) > 0
                wait_sec = now - self.last_green_at.get(app, now)
                if waiting and wait_sec >= self.max_red_wait:
                    starving_candidates.append((wait_sec, idx))

        if starving_candidates:
            starving_candidates.sort(reverse=True)
            chosen = starving_candidates[0][1]
            logger.info(f"Anti-starvation priority: selecting phase {self.phases[chosen]} (waited {starving_candidates[0][0]:.0f}s)")
            return chosen

        return (self.active_phase_idx + 1) % max(1, len(self.phases))

    def tick(self, approach_telemetry: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
        """
        Advances the traffic controller state machine by one tick.
        """
        now = time.time()
        telemetry = approach_telemetry or self.last_telemetry or {}
        if approach_telemetry is not None:
            self.last_telemetry = approach_telemetry

        # Check stream health across approaches
        if telemetry and self.directions:
            all_down = all(not self._is_stream_healthy(telemetry.get(d, {})) for d in self.directions)
            self.fail_safe_mode = all_down
        else:
            self.fail_safe_mode = False

        # Standalone / 1-road advisory-only mode
        if self.standalone or len(self.directions) <= 1:
            self.phase_state = "ADVISORY_MONITORING"
            return self.get_current_signal_states(remaining_seconds=0, telemetry=telemetry)

        # Update last_green_at for currently green approaches
        if self.phase_state in ("GREEN_ACTIVE", "EMERGENCY_GREEN_CORRIDOR"):
            for d in self.active_approaches:
                self.last_green_at[d] = now

        # Check emergency presence hold/auto-clear when live detector drives it
        if telemetry and self.emergency_active and self.emergency_approach:
            em_info = telemetry.get(self.emergency_approach, {})
            if em_info.get("hasEmergencyVehicle"):
                self.emergency_last_seen_at = now
                if self.phase_state == "EMERGENCY_GREEN_CORRIDOR":
                    # Hold green while emergency vehicle remains present (refresh window)
                    elapsed_hold = now - self.current_phase_start
                    if elapsed_hold > (self.current_phase_duration - 5):
                        self.current_phase_duration = min(90, self.current_phase_duration + 10)

        elapsed = now - self.current_phase_start
        remaining = max(0, int(round(self.current_phase_duration - elapsed)))

        # Animal hazard hold check (only if any stream reports active animal hazard)
        hazard_approaches = [d for d in self.directions if telemetry.get(d, {}).get("animalHazardDetected")]
        if hazard_approaches and not self.emergency_active:
            self.hazard_active = True
            self.hazard_reason = f"Stray animal hazard detected on {', '.join(hazard_approaches)}"
            if self.phase_state not in ("HAZARD_ALL_RED_PAUSE",):
                self.phase_state = "HAZARD_ALL_RED_PAUSE"
                self.current_phase_start = now
                self.current_phase_duration = 10
            return self.get_current_signal_states(remaining_seconds=max(0, int(round(self.current_phase_duration - (now - self.current_phase_start)))), telemetry=telemetry)
        elif self.hazard_active and not hazard_approaches:
            self.hazard_active = False
            self.hazard_reason = None
            self.phase_state = "ALL_RED_CLEARANCE"
            self.current_phase_start = now
            self.current_phase_duration = self.all_red_time

        # Pedestrian crosswalk extension check near end of GREEN_ACTIVE
        if self.phase_state == "GREEN_ACTIVE" and remaining <= 5 and not self.pedestrian_extended_this_phase:
            ped_busy = any(
                telemetry.get(d, {}).get("pedestrianCrosswalkOccupied")
                for d in self.active_approaches
            )
            if ped_busy:
                self.current_phase_duration = min(self.max_green + 10, self.current_phase_duration + 5)
                self.pedestrian_extended_this_phase = True
                remaining = max(0, int(round(self.current_phase_duration - (now - self.current_phase_start))))
                logger.info("Pedestrian crosswalk occupied: extended green clearance by +5s.")

        # ----------------------------------------------------
        # EMERGENCY PHASES
        # ----------------------------------------------------
        if self.emergency_active:
            if self.phase_state == "EMERGENCY_YELLOW_CLEARANCE":
                if remaining <= 0:
                    self.phase_state = "EMERGENCY_ALL_RED"
                    self.current_phase_duration = 1.5
                    self.current_phase_start = now
                    remaining = 2
                    logger.info("Signal Phase: EMERGENCY_ALL_RED (1.5s)")

            elif self.phase_state == "EMERGENCY_ALL_RED":
                if remaining <= 0:
                    target_idx = self._find_phase_for_approach(self.emergency_approach or self.active_direction)
                    self.active_phase_idx = target_idx
                    self.active_approaches = [self.emergency_approach] if self.emergency_approach else list(self.phases[target_idx])
                    self.active_direction = self.active_approaches[0]
                    self.phase_state = "EMERGENCY_GREEN_CORRIDOR"
                    self.current_phase_duration = 45
                    self.current_phase_start = now
                    remaining = 45
                    logger.info(f"GREEN CORRIDOR ACTIVE: Approach {self.active_direction} is now GREEN!")

            elif self.phase_state == "EMERGENCY_GREEN_CORRIDOR":
                if remaining <= 0:
                    logger.info("Emergency corridor timeout reached. Clearing pre-emption.")
                    self.clear_emergency_preemption()

            return self.get_current_signal_states(remaining_seconds=remaining, telemetry=telemetry)

        # ----------------------------------------------------
        # STANDARD ADAPTIVE / FAIL-SAFE PHASES
        # ----------------------------------------------------
        if remaining <= 0:
            if self.phase_state == "GREEN_ACTIVE":
                self.phase_state = "YELLOW_CLEARANCE"
                self.current_phase_duration = self.yellow_time
                self.current_phase_start = now
                remaining = self.yellow_time
                self.pedestrian_extended_this_phase = False
                logger.info(f"Signal Phase: {self.active_approaches} -> YELLOW_CLEARANCE ({self.yellow_time}s)")

            elif self.phase_state == "YELLOW_CLEARANCE":
                self.phase_state = "ALL_RED_CLEARANCE"
                self.current_phase_duration = self.all_red_time
                self.current_phase_start = now
                remaining = self.all_red_time
                logger.info(f"Signal Phase: ALL_RED_CLEARANCE ({self.all_red_time}s)")

            elif self.phase_state == "ALL_RED_CLEARANCE":
                if telemetry:
                    self.calculate_webster_allocations(telemetry)

                if self.interrupted_direction and self.interrupted_phase_idx is None:
                    self.active_phase_idx = self._find_phase_for_approach(self.interrupted_direction)
                    self.active_approaches = list(self.phases[self.active_phase_idx])
                    self.active_direction = self.interrupted_direction
                    green_time = self.interrupted_remaining or self.allocated_green.get(self.active_direction, self.min_green)
                    self.interrupted_direction = None
                    self.interrupted_remaining = 0
                else:
                    next_idx = self._select_next_phase(now, telemetry)
                    if next_idx <= self.active_phase_idx:
                        self.cycle_count += 1
                    self.active_phase_idx = next_idx
                    self.active_approaches = list(self.phases[next_idx])
                    self.active_direction = self.active_approaches[0] if self.active_approaches else ""
                    if self.fail_safe_mode:
                        green_time = self.fail_safe_fixed_green
                    elif self.interrupted_remaining > 0 and self.interrupted_direction in self.active_approaches:
                        green_time = self.interrupted_remaining
                        self.interrupted_direction = None
                        self.interrupted_remaining = 0
                    else:
                        green_time = (
                            self.phase_green_times[next_idx]
                            if next_idx < len(self.phase_green_times)
                            else self.min_green
                        )

                self.phase_state = "GREEN_ACTIVE"
                self.current_phase_duration = green_time
                self.current_phase_start = now
                remaining = self.current_phase_duration
                for d in self.active_approaches:
                    self.last_green_at[d] = now
                logger.info(f"Signal Phase: Switched to {self.active_approaches} GREEN_ACTIVE ({green_time}s)")

        return self.get_current_signal_states(remaining_seconds=remaining, telemetry=telemetry)

    def _build_reason_and_confidence(
        self,
        approach: str,
        state: str,
        remaining_seconds: int,
        telemetry: Dict[str, Dict[str, Any]]
    ) -> Dict[str, Any]:
        data = telemetry.get(approach, {})
        stream_health = str(data.get("streamStatus", "LIVE")).upper()
        q = int(data.get("queueCount", data.get("activeVehicles", 0)))

        # Confidence reflects stream health
        if stream_health == "LIVE":
            confidence = 0.92
        elif stream_health == "CONNECTING":
            confidence = 0.50
        elif stream_health == "STALLED":
            confidence = 0.35
        else:
            confidence = 0.20

        if self.standalone or len(self.directions) <= 1:
            return {
                "state": "N/A",
                "secondsRemaining": 0,
                "reason": "Advisory only — standalone road (no conflicting approaches)",
                "confidence": confidence,
                "streamHealth": stream_health
            }

        if self.hazard_active:
            return {
                "state": state,
                "secondsRemaining": remaining_seconds,
                "reason": f"ALL-RED CAUTION: {self.hazard_reason}",
                "confidence": confidence,
                "streamHealth": stream_health
            }

        if self.emergency_active:
            if approach == self.emergency_approach and state == "GREEN":
                reason = f"GREEN: {self.emergency_vehicle_type or 'Emergency vehicle'} priority corridor"
            else:
                reason = f"{state}: Emergency preemption active on {self.emergency_approach}"
            return {
                "state": state,
                "secondsRemaining": remaining_seconds,
                "reason": reason,
                "confidence": confidence,
                "streamHealth": stream_health
            }

        if self.fail_safe_mode:
            reason = f"{state}: FAIL-SAFE fixed-time schedule (all streams offline/stalled)"
        elif stream_health in ("OFFLINE", "STALLED"):
            reason = f"{state}: Stream {stream_health.lower()} — using fixed-time fallback"
        elif state == "GREEN":
            # Compare against other healthy approaches
            max_q = max(
                [int(telemetry.get(d, {}).get("queueCount", telemetry.get(d, {}).get("activeVehicles", 0)))
                 for d in self.directions],
                default=0
            )
            if q > 0 and q >= max_q:
                reason = f"GREEN: Longest queue ({q} queued)"
            elif q > 0:
                reason = f"GREEN: Serving {q} queued vehicles ({self.allocated_green.get(approach, self.min_green)}s split)"
            else:
                reason = f"GREEN: Scheduled phase turn ({self.allocated_green.get(approach, self.min_green)}s min)"
        elif state == "YELLOW":
            reason = f"YELLOW: Clearance before next phase ({remaining_seconds}s)"
        else:
            active_lbl = "+".join(self.active_approaches) if self.active_approaches else "other road"
            reason = f"RED: {active_lbl} currently active ({q} waiting)"

        return {
            "state": state,
            "secondsRemaining": remaining_seconds,
            "reason": reason,
            "confidence": confidence,
            "streamHealth": stream_health
        }

    def get_current_signal_states(
        self,
        remaining_seconds: Optional[int] = None,
        telemetry: Optional[Dict[str, Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        Returns snapshot of current signal states across all approaches.
        Safety Invariant: Conflicting approaches are NEVER simultaneously GREEN.
        """
        tele = telemetry if telemetry is not None else self.last_telemetry
        if remaining_seconds is None:
            elapsed = time.time() - self.current_phase_start
            remaining_seconds = max(0, int(round(self.current_phase_duration - elapsed)))

        advisory_only = self.standalone or len(self.directions) <= 1

        signal_states: Dict[str, str] = {}
        approaches_decision: Dict[str, Dict[str, Any]] = {}
        warnings: List[str] = []

        if advisory_only:
            for d in self.directions:
                signal_states[d] = "N/A"
                approaches_decision[d] = self._build_reason_and_confidence(d, "N/A", 0, tele)
            warnings.append("Standalone / single road: status monitoring only (no junction signal plan).")
        else:
            for d in self.directions:
                if self.phase_state in ["ALL_RED_CLEARANCE", "EMERGENCY_ALL_RED", "HAZARD_ALL_RED_PAUSE"]:
                    st = "RED"
                elif d in self.active_approaches:
                    if self.phase_state in ["GREEN_ACTIVE", "EMERGENCY_GREEN_CORRIDOR"]:
                        st = "GREEN"
                    elif self.phase_state in ["YELLOW_CLEARANCE", "EMERGENCY_YELLOW_CLEARANCE"]:
                        st = "YELLOW"
                    else:
                        st = "RED"
                else:
                    st = "RED"
                signal_states[d] = st
                approaches_decision[d] = self._build_reason_and_confidence(d, st, remaining_seconds, tele)

            # Collect stream health warnings
            for d in self.directions:
                sh = approaches_decision[d]["streamHealth"]
                if sh in ("OFFLINE", "STALLED"):
                    warnings.append(f"Approach {d} stream is {sh} — using fixed-time fallback.")
            if self.fail_safe_mode:
                warnings.insert(0, "FAIL-SAFE MODE: All streams offline/stalled; running fixed-time schedule.")

        return {
            "activeDirection": self.active_direction,
            "activeApproaches": list(self.active_approaches),
            "activePhaseIndex": self.active_phase_idx,
            "phases": [list(p) for p in self.phases],
            "phaseState": self.phase_state,
            "remainingSeconds": 0 if advisory_only else remaining_seconds,
            "allocatedGreenSeconds": self.allocated_green.get(self.active_direction, self.min_green),
            "signalStates": signal_states,
            "approachesDecision": approaches_decision,
            "failSafeMode": self.fail_safe_mode,
            "advisoryOnly": advisory_only,
            "warnings": warnings,
            "advisoryNotice": ADVISORY_WARNING,
            "cycleCount": self.cycle_count,
            "emergencyOverride": {
                "isActive": self.emergency_active,
                "approach": self.emergency_approach,
                "vehicleType": self.emergency_vehicle_type
            }
        }
