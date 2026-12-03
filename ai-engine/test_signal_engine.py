"""
Unit tests for the Part 5 Adaptive Signal Decision Engine.
Verifies:
- Never two conflicting GREENs simultaneously
- Min/max green, yellow, and all-red bounds respected
- Anti-starvation prioritizes approaches waiting beyond max_red_wait
- Emergency preemption safe clearance + hold + resume
- Fail-safe mode on single stream loss and all-streams offline
- Dynamic N = 1, 2, 3, 4, 6, 8 approaches
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from traffic.adaptive_controller import AdaptiveSignalController


def assert_no_conflicting_greens(state_dict, controller):
    signals = state_dict["signalStates"]
    green_apps = [a for a, s in signals.items() if s == "GREEN"]
    if not green_apps:
        return
    # Every simultaneously GREEN pair must belong to the same non-conflicting phase
    matching_phases = [p for p in controller.phases if all(g in p for g in green_apps)]
    assert len(matching_phases) >= 1, f"Conflicting approaches GREEN simultaneously: {green_apps} (phases={controller.phases})"


def test_n_approaches_safety():
    # N = 1 standalone advisory-only
    c1 = AdaptiveSignalController(approaches=["NORTH"], standalone=True)
    s1 = c1.tick({"NORTH": {"queueCount": 5, "streamStatus": "LIVE"}})
    assert s1["advisoryOnly"] is True
    assert s1["signalStates"]["NORTH"] == "N/A"
    assert "Advisory only" in s1["approachesDecision"]["NORTH"]["reason"]

    # N = 2, 3, 4, 6, 8
    for n in [2, 3, 4, 6, 8]:
        if n == 4:
            apps = ["NORTH", "SOUTH", "EAST", "WEST"]
        else:
            apps = [f"ROAD_{i+1}" for i in range(n)]
        ctrl = AdaptiveSignalController(
            min_green=10,
            max_green=60,
            yellow_time=3,
            all_red_time=2,
            max_red_wait=120,
            approaches=apps,
            group_opposing=True
        )
        tele = {a: {"queueCount": i + 1, "flowRateVph": (i + 1) * 180.0, "streamStatus": "LIVE"} for i, a in enumerate(apps)}
        alloc = ctrl.calculate_webster_allocations(tele)
        for a, g in alloc["allocatedGreenSeconds"].items():
            assert 10 <= g <= 60, f"Green {g}s out of [10, 60] bounds for N={n}"

        # Step through multiple phase changes and verify no conflicting greens ever occur
        for _ in range(n * 3 + 2):
            ctrl.current_phase_start = time.time() - (ctrl.current_phase_duration + 1)
            snap = ctrl.tick(tele)
            assert_no_conflicting_greens(snap, ctrl)


def test_opposing_ns_ew_grouping():
    ctrl = AdaptiveSignalController(
        min_green=10, max_green=60, yellow_time=3, all_red_time=2,
        approaches=["NORTH", "SOUTH", "EAST", "WEST"],
        group_opposing=True
    )
    assert ctrl.phases == [["NORTH", "SOUTH"], ["EAST", "WEST"]]
    tele = {
        "NORTH": {"queueCount": 8, "streamStatus": "LIVE"},
        "SOUTH": {"queueCount": 6, "streamStatus": "LIVE"},
        "EAST":  {"queueCount": 2, "streamStatus": "LIVE"},
        "WEST":  {"queueCount": 1, "streamStatus": "LIVE"}
    }
    s = ctrl.tick(tele)
    assert s["signalStates"]["NORTH"] == "GREEN" and s["signalStates"]["SOUTH"] == "GREEN"
    assert s["signalStates"]["EAST"] == "RED" and s["signalStates"]["WEST"] == "RED"

    # Advance through yellow -> all-red -> E+W green
    ctrl.current_phase_start = time.time() - 60
    s_y = ctrl.tick(tele)
    assert s_y["signalStates"]["NORTH"] == "YELLOW" and s_y["signalStates"]["SOUTH"] == "YELLOW"
    ctrl.current_phase_start = time.time() - 10
    s_ar = ctrl.tick(tele)
    assert all(v == "RED" for v in s_ar["signalStates"].values())
    ctrl.current_phase_start = time.time() - 10
    s_ew = ctrl.tick(tele)
    assert s_ew["signalStates"]["EAST"] == "GREEN" and s_ew["signalStates"]["WEST"] == "GREEN"
    assert s_ew["signalStates"]["NORTH"] == "RED" and s_ew["signalStates"]["SOUTH"] == "RED"


def test_anti_starvation():
    apps = ["R1", "R2", "R3"]
    ctrl = AdaptiveSignalController(
        min_green=10, max_green=60, yellow_time=3, all_red_time=2,
        max_red_wait=120, approaches=apps
    )
    now = time.time()
    # Pretend R3 has been waiting 135s while R1 is finishing ALL_RED_CLEARANCE
    ctrl.last_green_at["R3"] = now - 135.0
    ctrl.last_green_at["R2"] = now - 20.0
    ctrl.active_phase_idx = 0  # R1
    ctrl.phase_state = "ALL_RED_CLEARANCE"
    ctrl.current_phase_start = now - 5.0
    ctrl.current_phase_duration = 2.0

    tele = {
        "R1": {"queueCount": 5, "streamStatus": "LIVE"},
        "R2": {"queueCount": 5, "streamStatus": "LIVE"},
        "R3": {"queueCount": 3, "streamStatus": "LIVE"}
    }
    s = ctrl.tick(tele)
    assert s["activeDirection"] == "R3", f"Expected starving R3 to get next green, got {s['activeDirection']}"
    assert s["signalStates"]["R3"] == "GREEN"


def test_emergency_preemption_and_failsafe():
    apps = ["NORTH", "SOUTH", "EAST", "WEST"]
    ctrl = AdaptiveSignalController(
        min_green=10, max_green=60, yellow_time=3, all_red_time=2,
        approaches=apps, group_opposing=True
    )
    ctrl.trigger_emergency_preemption("EAST", "AMBULANCE")
    assert ctrl.phase_state == "EMERGENCY_YELLOW_CLEARANCE"
    ctrl.current_phase_start = time.time() - 5
    ctrl.tick()
    assert ctrl.phase_state == "EMERGENCY_ALL_RED"
    ctrl.current_phase_start = time.time() - 5
    s_em = ctrl.tick()
    assert s_em["signalStates"]["EAST"] == "GREEN"
    assert s_em["signalStates"]["NORTH"] == "RED"
    assert s_em["signalStates"]["SOUTH"] == "RED"
    assert s_em["signalStates"]["WEST"] == "RED"
    ctrl.clear_emergency_preemption()

    # Single stream offline -> warning + fixed fallback for that stream
    tele_partial = {
        "NORTH": {"queueCount": 10, "streamStatus": "LIVE"},
        "SOUTH": {"queueCount": 4, "streamStatus": "LIVE"},
        "EAST":  {"queueCount": 99, "streamStatus": "OFFLINE"},
        "WEST":  {"queueCount": 2, "streamStatus": "LIVE"}
    }
    alloc = ctrl.calculate_webster_allocations(tele_partial)
    assert alloc["allocatedGreenSeconds"]["EAST"] == ctrl.fail_safe_fixed_green
    s_partial = ctrl.tick(tele_partial)
    assert s_partial["failSafeMode"] is False
    assert any("OFFLINE" in w for w in s_partial["warnings"])

    # All streams offline -> FAIL-SAFE MODE
    tele_down = {a: {"queueCount": 5, "streamStatus": "OFFLINE"} for a in apps}
    s_down = ctrl.tick(tele_down)
    assert s_down["failSafeMode"] is True
    assert any("FAIL-SAFE MODE" in w for w in s_down["warnings"])


if __name__ == "__main__":
    test_n_approaches_safety()
    test_opposing_ns_ew_grouping()
    test_anti_starvation()
    test_emergency_preemption_and_failsafe()
    print("✅ ALL SIGNAL ENGINE UNIT TESTS PASSED (N=1,2,3,4,6,8, anti-starvation, emergency, fail-safe)")
