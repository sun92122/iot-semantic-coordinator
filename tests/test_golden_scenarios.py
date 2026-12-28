"""Golden numerical regression tests & algorithmic invariant tests (agent.md Section 7)."""

from __future__ import annotations

import math

import pytest

from coordinator.models import (
    CoordinationConfig,
    CoordinationRequest,
    DeviceState,
    Rule,
)
from coordinator.queue_manager import ActionDispatcherPy, CoordinationEngine
from coordinator.weight_engine import compute_aging, compute_rule_weight, compute_urgency
from simulator.scenarios import (
    generate_scalability_instance,
    make_classroom_device_states,
    scenario_3_semantic_and_dedup,
    scenario_4_safety_override_vs_aging,
    scenario_5_thrashing_cooldown_trace,
    scenario_a_lab7_conflict,
    scenario_b_classroom_budget,
)


def test_scenario_a_lab7_semantic_conflict_proposed_vs_fcfs():
    engine = CoordinationEngine()
    states, rules, budget = scenario_a_lab7_conflict(timestamp=1733804254)
    req = CoordinationRequest(
        timestamp=1733804254,
        power_budget_w=budget,
        current_device_states=states,
        triggered_rules=rules,
    )

    # Before: FCFS (Lab 7 original)
    fcfs_res = engine.coordinate(req, method="fcfs", use_internal_queue=False)
    assert len(fcfs_res.dispatch_commands) == 5
    assert fcfs_res.conflict_count > 0
    ac_actions = [c.action for c in fcfs_res.dispatch_commands if c.target_device == "AC"]
    assert ac_actions == ["ON", "OFF", "OFF", "ON"]
    assert fcfs_res.updated_device_states["AC"].normalized_state() == "ON"

    # After: Proposed Method (KCG-ILP)
    prop_res = engine.coordinate(req, method="proposed", use_internal_queue=True)
    assert set(prop_res.selected_rules) == {"R2", "R3", "R5"}
    assert set(prop_res.rejected_by_conflict) == {"R1", "R4"}
    assert prop_res.queued_by_resource == []
    assert prop_res.selected_total_weight == pytest.approx(15.0)
    assert prop_res.conflict_count == 0
    assert len(prop_res.dispatch_commands) == 2
    cmd_pairs = {(c.target_device, c.action) for c in prop_res.dispatch_commands}
    assert cmd_pairs == {("AC", "OFF"), ("Lamp", "ON")}
    assert prop_res.updated_device_states["AC"].normalized_state() == "OFF"
    assert prop_res.updated_device_states["Lamp"].normalized_state() == "ON"


def test_scenario_b_classroom_3000w_tie_breaking():
    engine = CoordinationEngine()
    states, rules, budget = scenario_b_classroom_budget(
        timestamp=1733804254, power_budget_w=3000.0, temperature_c=33.0
    )
    req = CoordinationRequest(
        timestamp=1733804254,
        power_budget_w=budget,
        current_device_states=states,
        triggered_rules=rules,
    )

    # FCFS overloads to 4,300 W
    fcfs_res = engine.coordinate(req, method="fcfs", use_internal_queue=False)
    assert fcfs_res.total_allocated_power_w == pytest.approx(4300.0)
    assert fcfs_res.overload is True

    # Proposed strictly prefers {R1, R2, R4} (2,300 W, W=24) over {R2, R3, R4, R5} (2,800 W, W=24)
    prop_res = engine.coordinate(req, method="proposed", use_internal_queue=True)
    assert set(prop_res.selected_rules) == {"R1", "R2", "R4"}
    assert prop_res.total_allocated_power_w == pytest.approx(2300.0)
    assert prop_res.selected_total_weight == pytest.approx(24.0)
    assert set(prop_res.queued_by_resource) == {"R3", "R5"}
    assert prop_res.overload is False
    assert prop_res.conflict_count == 0


def test_scenario_b_pure_power_tie_break_without_switching_penalty():
    """Verify eps=1e-5 alone breaks the weight-24 tie in favor of 2,300 W over 2,800 W."""
    cfg = CoordinationConfig(power_tie_break_eps=1e-5, switching_penalty_lambda=0.0)
    engine = CoordinationEngine(config=cfg)
    states, rules, budget = scenario_b_classroom_budget(power_budget_w=3000.0, temperature_c=33.0)
    req = CoordinationRequest(
        timestamp=1733804254,
        power_budget_w=budget,
        current_device_states=states,
        triggered_rules=rules,
    )
    res = engine.coordinate(req, method="proposed", use_internal_queue=False)
    assert set(res.selected_rules) == {"R1", "R2", "R4"}
    assert res.total_allocated_power_w == pytest.approx(2300.0)
    assert res.selected_total_weight == pytest.approx(24.0)


def test_scenario_b_variant_2000w_slider():
    engine = CoordinationEngine()
    states, rules, budget = scenario_b_classroom_budget(
        timestamp=1733804254, power_budget_w=2000.0, temperature_c=33.0
    )
    req = CoordinationRequest(
        timestamp=1733804254,
        power_budget_w=budget,
        current_device_states=states,
        triggered_rules=rules,
    )
    res = engine.coordinate(req, method="proposed", use_internal_queue=True)
    assert set(res.selected_rules) == {"R2", "R3", "R4"}
    assert res.total_allocated_power_w == pytest.approx(1600.0)
    assert res.selected_total_weight == pytest.approx(21.0)
    assert {"R1", "R5"}.issubset(set(res.queued_by_resource))
    assert res.overload is False


def test_scenario_c_aging_and_ac_release():
    engine = CoordinationEngine()
    t0 = 1733804254
    states, rules, budget = scenario_b_classroom_budget(
        timestamp=t0, power_budget_w=3000.0, temperature_c=33.0
    )
    res0 = engine.coordinate(
        CoordinationRequest(
            timestamp=t0, power_budget_w=budget, current_device_states=states, triggered_rules=rules
        ),
        method="proposed",
    )
    assert res0.total_allocated_power_w == pytest.approx(2300.0)
    assert {q.rule.rule_id for q in res0.waiting_queue} == {"R3", "R5"}
    w5_0 = next(q.current_weight for q in res0.waiting_queue if q.rule.rule_id == "R5")
    f5_0 = next(q.aging_factor for q in res0.waiting_queue if q.rule.rule_id == "R5")
    assert f5_0 == pytest.approx(0.0)

    # Fast-forward +5 minutes
    t1 = t0 + 300
    res1 = engine.coordinate(
        CoordinationRequest(
            timestamp=t1,
            power_budget_w=budget,
            current_device_states=res0.updated_device_states,
            triggered_rules=[],
        ),
        method="proposed",
    )
    assert res1.total_allocated_power_w == pytest.approx(2300.0)  # Running AC/Vent/Lamp preserved
    w5_1 = next(q.current_weight for q in res1.waiting_queue if q.rule.rule_id == "R5")
    f5_1 = next(q.aging_factor for q in res1.waiting_queue if q.rule.rule_id == "R5")
    assert f5_1 == pytest.approx(1.0 - math.exp(-0.5), abs=1e-3)
    assert w5_1 > w5_0

    # Fast-forward another +5 minutes (+10 min total)
    t2 = t1 + 300
    res2 = engine.coordinate(
        CoordinationRequest(
            timestamp=t2,
            power_budget_w=budget,
            current_device_states=res1.updated_device_states,
            triggered_rules=[],
        ),
        method="proposed",
    )
    w5_2 = next(q.current_weight for q in res2.waiting_queue if q.rule.rule_id == "R5")
    f5_2 = next(q.aging_factor for q in res2.waiting_queue if q.rule.rule_id == "R5")
    assert f5_2 == pytest.approx(1.0 - math.exp(-1.0), abs=1e-3)
    assert w5_2 > w5_1

    # Aging remains strictly bounded and cannot override safety-critical rule
    assert compute_aging(100000.0, kappa=0.1) <= 1.0
    safe_rule = Rule(
        rule_id="SAFE",
        target_device="AC",
        action="OFF",
        base_priority=1.0,
        sensor_value=3200.0,
        threshold=3000.0,
        max_deviation=1000.0,
        is_safety_critical=True,
    )
    aged_conv = Rule(
        rule_id="CONV",
        target_device="WaterHeater",
        action="ON",
        base_priority=0.35,
        sensor_value=48.0,
        threshold=55.0,
        max_deviation=20.0,
        is_safety_critical=False,
    )
    assert compute_rule_weight(safe_rule, wait_minutes=0.0) > compute_rule_weight(
        aged_conv, wait_minutes=10000.0
    )

    # Simulate AC reaching setpoint -> OFF (releasing 1,500 W)
    released_states = {k: v.model_copy(deep=True) for k, v in res2.updated_device_states.items()}
    released_states["AC"].state = "OFF"
    released_states["AC"].last_switch_ts = t2
    res3 = engine.coordinate(
        CoordinationRequest(
            timestamp=t2,
            power_budget_w=budget,
            current_device_states=released_states,
            triggered_rules=[],
        ),
        method="proposed",
    )
    assert set(res3.selected_rules) == {"R3", "R5"}
    assert res3.total_allocated_power_w == pytest.approx(2800.0)
    assert res3.waiting_queue == []
    assert res3.updated_device_states["WaterHeater"].normalized_state() == "ON"
    assert res3.updated_device_states["Dehumidifier"].normalized_state() == "ON"


def test_double_triggered_ac_on_counts_power_once():
    engine = CoordinationEngine()
    states = make_classroom_device_states(on_devices=set(), timestamp=1000)
    rules = [
        Rule(
            rule_id="AC_TEMP",
            target_device="AC",
            action="ON",
            power_w=1500.0,
            base_priority=0.8,
            sensor_value=34.0,
            threshold=26.0,
            max_deviation=10.0,
        ),
        Rule(
            rule_id="AC_HUM",
            target_device="AC",
            action="ON",
            power_w=1500.0,
            base_priority=0.7,
            sensor_value=85.0,
            threshold=70.0,
            max_deviation=25.0,
        ),
    ]
    res = engine.coordinate(
        CoordinationRequest(
            timestamp=1000, power_budget_w=2000.0, current_device_states=states, triggered_rules=rules
        ),
        method="proposed",
    )
    # Must fit in 2,000 W because AC ON is charged ONCE (1,500 W), NOT 3,000 W!
    assert set(res.selected_rules) == {"AC_TEMP", "AC_HUM"}
    assert res.total_allocated_power_w == pytest.approx(1500.0)
    assert len(res.dispatch_commands) == 1
    assert res.dispatch_commands[0].target_device == "AC"
    assert res.dispatch_commands[0].action == "ON"


def test_semantic_conflict_ac_on_vs_window_open_and_heater():
    engine = CoordinationEngine()
    states = make_classroom_device_states(on_devices=set(), timestamp=1000)
    states["Window"] = DeviceState(state="CLOSE", power_w=0.0, last_switch_ts=0)
    states["Heater"] = DeviceState(state="OFF", power_w=1500.0, last_switch_ts=0)
    rules = [
        Rule(rule_id="AC_ON", target_device="AC", action="ON", power_w=1500.0, base_priority=0.85),
        Rule(rule_id="WIN_OPEN", target_device="Window", action="OPEN", power_w=0.0, base_priority=0.45),
        Rule(rule_id="HEAT_ON", target_device="Heater", action="ON", power_w=1500.0, base_priority=0.55),
    ]
    res = engine.coordinate(
        CoordinationRequest(
            timestamp=1000, power_budget_w=5000.0, current_device_states=states, triggered_rules=rules
        ),
        method="proposed",
        use_internal_queue=False,
    )
    assert res.selected_rules == ["AC_ON"]
    assert set(res.rejected_by_conflict) == {"WIN_OPEN", "HEAT_ON"}
    assert res.conflict_count == 0


def test_cooldown_lock_and_safety_override():
    cfg = CoordinationConfig(cooldown_seconds=300)
    engine = CoordinationEngine(config=cfg)
    states = {
        "AC": DeviceState(state="ON", power_w=1500.0, last_switch_ts=1000),
    }
    # Within cooldown (only 60s elapsed): non-safety OFF should be locked
    non_safe = [
        Rule(rule_id="R_COOL_OFF", target_device="AC", action="OFF", base_priority=0.9, is_safety_critical=False)
    ]
    res_locked = engine.coordinate(
        CoordinationRequest(
            timestamp=1060, power_budget_w=3000.0, current_device_states=states, triggered_rules=non_safe
        ),
        method="proposed",
        use_internal_queue=False,
    )
    assert res_locked.selected_rules == []
    assert res_locked.queued_by_resource == ["R_COOL_OFF"]

    # Safety-critical OFF overrides cooldown lock!
    safe = [
        Rule(rule_id="R_SAFE_OFF", target_device="AC", action="OFF", base_priority=1.0, is_safety_critical=True)
    ]
    res_override = engine.coordinate(
        CoordinationRequest(
            timestamp=1060, power_budget_w=3000.0, current_device_states=states, triggered_rules=safe
        ),
        method="proposed",
        use_internal_queue=False,
    )
    assert res_override.selected_rules == ["R_SAFE_OFF"]
    assert res_override.updated_device_states["AC"].normalized_state() == "OFF"


def test_queue_expiration_pruning_and_boolean_urgency():
    assert compute_urgency(Rule(rule_id="B", target_device="AC", action="OFF", is_boolean_sensor=True)) == 0.5
    engine = CoordinationEngine()
    states = make_classroom_device_states(on_devices={"AC", "WaterHeater"}, timestamp=1000)
    # Force Lamp to wait because AC (1500) + WaterHeater (1200) = 2700, only 300 left?
    # Use Dehumidifier (800 W) so it cannot fit (2700 + 800 = 3500 > 3000)
    expiring = Rule(
        rule_id="DEHUM_EXP",
        target_device="Dehumidifier",
        action="ON",
        power_w=800.0,
        base_priority=0.5,
        valid_until_ts=1120,  # expires after 2 minutes
    )
    r1 = engine.coordinate(
        CoordinationRequest(
            timestamp=1000, power_budget_w=3000.0, current_device_states=states, triggered_rules=[expiring]
        ),
        method="proposed",
    )
    assert r1.queued_by_resource == ["DEHUM_EXP"]
    assert len(engine.queue_manager) == 1

    # Advance 3 minutes -> expired rule pruned automatically
    r2 = engine.coordinate(
        CoordinationRequest(
            timestamp=1180, power_budget_w=3000.0, current_device_states=r1.updated_device_states, triggered_rules=[]
        ),
        method="proposed",
    )
    assert len(engine.queue_manager) == 0
    assert r2.waiting_queue == []


def test_fallback_solver_for_large_n_over_100():
    engine = CoordinationEngine()
    devices, rules, budget = generate_scalability_instance(num_rules=120, seed=7, power_budget_w=5000.0)
    res = engine.coordinate(
        CoordinationRequest(
            timestamp=1000, power_budget_w=budget, current_device_states=devices, triggered_rules=rules
        ),
        method="proposed",
        use_internal_queue=False,
    )
    assert res.solver_used == "greedy_local_search_fallback"
    assert res.total_allocated_power_w <= budget + 1e-6
    assert res.conflict_count == 0
    assert res.overload is False


def test_latency_under_10ms_for_n_30():
    engine = CoordinationEngine()
    engine.warmup()
    latencies = []
    for seed in range(50):
        devices, rules, budget = generate_scalability_instance(num_rules=30, seed=seed, power_budget_w=5000.0)
        res = engine.coordinate(
            CoordinationRequest(
                timestamp=1000 + seed,
                power_budget_w=budget,
                current_device_states=devices,
                triggered_rules=rules,
            ),
            method="proposed",
            use_internal_queue=False,
        )
        latencies.append(res.decision_latency_ms)
    mean_ms = sum(latencies) / len(latencies)
    assert mean_ms < 10.0, f"Expected mean latency < 10 ms for N=30, got {mean_ms:.2f} ms"


def test_stateful_power_budget_accounts_for_existing_on_devices():
    engine = CoordinationEngine()
    states = make_classroom_device_states(on_devices={"AC"}, timestamp=1000)  # 1,500 W already ON
    # Trigger WaterHeater (1,200 W) and Dehumidifier (800 W) -> together with AC = 3,500 W > 3,000 W
    rules = [
        Rule(rule_id="DEHUM", target_device="Dehumidifier", action="ON", power_w=800.0, base_priority=0.75),
        Rule(rule_id="WH", target_device="WaterHeater", action="ON", power_w=1200.0, base_priority=0.35),
    ]
    res = engine.coordinate(
        CoordinationRequest(
            timestamp=1000, power_budget_w=3000.0, current_device_states=states, triggered_rules=rules
        ),
        method="proposed",
        use_internal_queue=False,
    )
    assert res.selected_rules == ["DEHUM"]
    assert res.queued_by_resource == ["WH"]
    assert res.total_allocated_power_w == pytest.approx(2300.0)  # 1,500 AC + 800 Dehumidifier
    assert res.overload is False


def test_action_dispatcher_dedup_and_noop_suppression():
    from coordinator.models import DispatchCommand

    states = make_classroom_device_states(on_devices={"AC"}, timestamp=1000)
    cmds = [
        DispatchCommand(target_device="AC", action="OFF"),
        DispatchCommand(target_device="AC", action="OFF"),
        DispatchCommand(target_device="Lamp", action="OFF"),  # already OFF -> no-op
        DispatchCommand(target_device="Ventilation", action="ON"),
    ]
    actual, updated, switches = ActionDispatcherPy.dispatch(cmds, states, [], timestamp=1005)
    assert [(c.target_device, c.action) for c in actual] == [
        ("AC", "OFF"),
        ("Ventilation", "ON"),
    ]
    assert switches == 2
    assert updated["AC"].normalized_state() == "OFF"
    assert updated["Ventilation"].normalized_state() == "ON"


def test_scenario_3_semantic_antagonism_and_double_ac_dedup():
    engine = CoordinationEngine()
    states, rules, budget = scenario_3_semantic_and_dedup(timestamp=1733804254, power_budget_w=2000.0)
    req = CoordinationRequest(
        timestamp=1733804254,
        power_budget_w=budget,
        current_device_states=states,
        triggered_rules=rules,
    )

    fcfs_res = engine.coordinate(req, method="fcfs", use_internal_queue=False)
    assert fcfs_res.overload is True
    assert fcfs_res.total_allocated_power_w == pytest.approx(3300.0)
    assert fcfs_res.conflict_count > 0

    greedy_res = engine.coordinate(req, method="greedy_ratio", use_internal_queue=False)
    assert "R3" in greedy_res.selected_rules  # 0 W Window OPEN traps greedy ratio!
    assert "R1" not in greedy_res.selected_rules

    prop_res = engine.coordinate(req, method="proposed", use_internal_queue=False)
    assert set(prop_res.selected_rules) == {"R1", "R2", "R5"}
    assert set(prop_res.rejected_by_conflict) == {"R3", "R4"}
    assert prop_res.total_allocated_power_w == pytest.approx(1800.0)
    assert prop_res.overload is False
    assert prop_res.conflict_count == 0
    assert len(prop_res.dispatch_commands) == 2


def test_scenario_4_60min_aging_never_overrides_safety():
    engine = CoordinationEngine()
    states, rules, budget, ext_wait = scenario_4_safety_override_vs_aging(
        timestamp=1733804254, wait_minutes=60.0, power_budget_w=3000.0
    )
    req = CoordinationRequest(
        timestamp=1733804254,
        power_budget_w=budget,
        current_device_states=states,
        triggered_rules=rules,
    )

    fcfs_res = engine.coordinate(req, method="fcfs", use_internal_queue=False)
    assert fcfs_res.overload is True
    assert fcfs_res.updated_device_states["AC"].normalized_state() == "ON"

    prop_res = engine.coordinate(
        req, method="proposed", use_internal_queue=False, external_wait_minutes=ext_wait
    )
    assert "R_SAFE" in prop_res.selected_rules
    assert "R1_AGED" in prop_res.rejected_by_conflict
    assert prop_res.updated_device_states["AC"].normalized_state() == "OFF"
    assert prop_res.rule_weights["R_SAFE"] > prop_res.rule_weights["R1_AGED"] + 4.0
    assert prop_res.total_allocated_power_w == pytest.approx(2000.0)
    assert prop_res.overload is False


def test_scenario_5_thrashing_cooldown_and_safety_break():
    init_states, steps, budget = scenario_5_thrashing_cooldown_trace(
        timestamp=1733804254, power_budget_w=3000.0
    )
    eng_static = CoordinationEngine(
        config=CoordinationConfig(cooldown_seconds=0, switching_penalty_lambda=0.0)
    )
    eng_prop = CoordinationEngine(
        config=CoordinationConfig(cooldown_seconds=300, switching_penalty_lambda=0.05)
    )
    st_static = {k: v.model_copy(deep=True) for k, v in init_states.items()}
    st_prop = {k: v.model_copy(deep=True) for k, v in init_states.items()}
    sw_static = 0
    sw_prop = 0

    for st in steps:
        r_s = eng_static.coordinate(
            CoordinationRequest(
                timestamp=st["timestamp"],
                power_budget_w=budget,
                current_device_states=st_static,
                triggered_rules=st["rules"],
            ),
            method="static_ilp",
            use_internal_queue=False,
        )
        r_p = eng_prop.coordinate(
            CoordinationRequest(
                timestamp=st["timestamp"],
                power_budget_w=budget,
                current_device_states=st_prop,
                triggered_rules=st["rules"],
            ),
            method="proposed",
            use_internal_queue=False,
        )
        st_static = r_s.updated_device_states
        st_prop = r_p.updated_device_states
        sw_static += r_s.state_switches
        sw_prop += r_p.state_switches

    assert sw_prop < sw_static
    assert sw_prop == 2  # 1 startup ON + 1 safety overload OFF override
    assert st_prop["AC"].normalized_state() == "OFF"
