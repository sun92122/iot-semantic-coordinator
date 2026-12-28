"""Batch simulator evaluating 5 baselines across Scenarios A-D and 6 metrics."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from coordinator.conflict_graph import DEFAULT_SEMANTIC_CONFLICTS, conflict_type, resolve_device_power
from coordinator.models import CoordinationConfig, CoordinationRequest, DeviceState, Rule
from coordinator.queue_manager import CoordinationEngine
from simulator.scenarios import (
    build_rules_from_env,
    generate_scalability_instance,
    generate_scenario_c_trace,
    make_classroom_device_states,
    scenario_a_lab7_conflict,
    scenario_b_classroom_budget,
)

RESULTS_DIR = Path(__file__).resolve().parent / "results"

BASELINES: list[tuple[str, str]] = [
    ("fcfs", "FCFS (Lab 7)"),
    ("static_priority", "Static Priority + CG"),
    ("greedy_ratio", "Greedy (W/p) + CG"),
    ("static_ilp", "Static-Weight ILP"),
    ("proposed", "Proposed Method"),
]


def _make_engine(method: str) -> CoordinationEngine:
    if method == "proposed":
        cfg = CoordinationConfig(
            alpha=0.50,
            beta=0.30,
            gamma=0.20,
            kappa=0.1,
            power_tie_break_eps=1e-5,
            switching_penalty_lambda=0.05,
            cooldown_seconds=300,
            fallback_rule_threshold=100,
        )
    else:
        cfg = CoordinationConfig(
            power_tie_break_eps=0.0,
            switching_penalty_lambda=0.0,
            cooldown_seconds=0,
            fallback_rule_threshold=100,
        )
    return CoordinationEngine(config=cfg, auto_warmup=True)


def run_scenario_a() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for method, label in BASELINES:
        engine = _make_engine(method)
        states, rules, budget = scenario_a_lab7_conflict(timestamp=1733804254)
        res = engine.coordinate(
            CoordinationRequest(
                timestamp=1733804254,
                power_budget_w=budget,
                current_device_states=states,
                triggered_rules=rules,
            ),
            method=method,
            use_internal_queue=(method == "proposed"),
        )
        out[method] = {
            "label": label,
            "selected_rules": res.selected_rules,
            "rejected_by_conflict": res.rejected_by_conflict,
            "selected_weight": res.selected_total_weight,
            "power_w": res.total_allocated_power_w,
            "http_commands": len(res.dispatch_commands),
            "conflict_count": res.conflict_count,
            "conflict_rate_pct": round((res.conflict_count / max(1, len(rules))) * 100.0, 2),
            "latency_ms": res.decision_latency_ms,
        }
    return out


def run_scenario_b(power_budget_w: float = 3000.0) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for method, label in BASELINES:
        engine = _make_engine(method)
        states, rules, budget = scenario_b_classroom_budget(
            timestamp=1733804254, power_budget_w=power_budget_w, temperature_c=33.0
        )
        res = engine.coordinate(
            CoordinationRequest(
                timestamp=1733804254,
                power_budget_w=budget,
                current_device_states=states,
                triggered_rules=rules,
            ),
            method=method,
            use_internal_queue=(method == "proposed"),
        )
        out[method] = {
            "label": label,
            "selected_rules": res.selected_rules,
            "queued_by_resource": res.queued_by_resource,
            "selected_weight": res.selected_total_weight,
            "power_w": res.total_allocated_power_w,
            "overload": res.overload,
            "utilization_pct": round((res.total_allocated_power_w / budget) * 100.0, 2),
            "latency_ms": res.decision_latency_ms,
        }
    return out


def _estimate_non_conflict_on_demand(
    rules: list[Rule],
    states: dict[str, DeviceState],
) -> float:
    """Total power requested if all triggered ON rules + kept ON devices were active."""
    demand: dict[str, float] = {
        dev: resolve_device_power(dev, rules, states)
        for dev, st in states.items()
        if st.normalized_state() == "ON"
    }
    for r in rules:
        if r.normalized_action() == "ON":
            demand[r.target_device] = resolve_device_power(r.target_device, rules, states)
        elif r.normalized_action() == "OFF" and r.is_safety_critical:
            demand.pop(r.target_device, None)
    return float(sum(demand.values()))


def _count_non_conflict_rules(rules: list[Rule]) -> int:
    """Approximate cardinality of the maximum non-conflicting subset of triggered rules."""
    # Group by (device, action); direct conflicts eliminate the weaker side from ideal count
    seen_devs: dict[str, str] = {}
    count = 0
    for r in sorted(rules, key=lambda x: (not x.is_safety_critical, -x.base_priority)):
        key = (r.target_device, r.normalized_action())
        if r.target_device in seen_devs and seen_devs[r.target_device] != r.normalized_action():
            continue
        if any(
            conflict_type(key, (d, a), DEFAULT_SEMANTIC_CONFLICTS) is not None
            for d, a in seen_devs.items()
        ):
            continue
        seen_devs[r.target_device] = r.normalized_action()
        count += 1
    return max(1, count)


def run_scenario_c(steps: int = 1440, power_budget_w: float = 3000.0, seed: int = 42) -> dict[str, Any]:
    """Run 24-hour (1,440 x 1 min) closed-loop smart classroom simulation."""
    trace = generate_scenario_c_trace(steps=steps, power_budget_w=power_budget_w, seed=seed)
    metrics: dict[str, Any] = {}
    power_traces: dict[str, list[float]] = {}
    hours = [env.hour for env in trace]

    for method, label in BASELINES:
        engine = _make_engine(method)
        states = make_classroom_device_states(on_devices=set(), timestamp=trace[0].timestamp)
        states["Projector"] = DeviceState(state="OFF", power_w=400.0, last_switch_ts=0)
        states["Window"] = DeviceState(state="CLOSE", power_w=0.0, last_switch_ts=0)
        states["Heater"] = DeviceState(state="OFF", power_w=1500.0, last_switch_ts=0)

        indoor_temp = trace[0].temp_sensor_c
        indoor_hum = trace[0].humidity_pct
        indoor_co2 = trace[0].co2_ppm
        water_temp_c = 55.0
        water_demand_until_ts = 0

        latencies: list[float] = []
        total_conflicts = 0
        total_triggered = 0
        total_switches = 0
        overload_count = 0
        overloaded_utils: list[float] = []
        pwr_series: list[float] = []

        # Episode-based Rule Satisfaction & Waiting Time tracking over non-conflicting ON rules
        # Tuple: (rule_id -> [start_ts, deadline_ts, served_bool])
        tracked_on_rules = {"C_AC_ON_TEMP", "C_VENT_ON", "C_DEHUM_ON", "C_LAMP_ON", "C_PROJ_ON", "C_WH_ON"}
        active_episodes: dict[str, tuple[int, int]] = {}
        episode_total = 0
        episode_satisfied = 0
        wait_times_min: list[float] = []
        max_wait_observed = 0.0

        for env in trace:
            if env.water_draw_event:
                water_temp_c = 46.0
                water_demand_until_ts = env.timestamp + 30 * 60

            rules = build_rules_from_env(
                env,
                indoor_temp,
                indoor_hum,
                indoor_co2,
                states,
                water_temp_c=water_temp_c,
                water_demand_until_ts=water_demand_until_ts,
            )
            req = CoordinationRequest(
                timestamp=env.timestamp,
                power_budget_w=env.power_budget_w,
                current_device_states=states,
                triggered_rules=rules,
            )
            on_demand_w = _estimate_non_conflict_on_demand(rules, states)
            cur_rids = {x.rule_id for x in rules}
            res = engine.coordinate(
                req,
                method=method,
                use_internal_queue=(method == "proposed"),
                prune_predicate=lambda qr, cr=cur_rids, wt=water_temp_c, wd=water_demand_until_ts, ts=env.timestamp: (
                    (qr.rule_id in cr) or (qr.rule_id == "C_WH_ON" and wt < 54.0 and ts <= wd)
                ),
            )
            states = res.updated_device_states
            latencies.append(res.decision_latency_ms)
            total_conflicts += res.conflict_count
            total_triggered += len(rules)
            total_switches += res.state_switches
            if res.overload:
                overload_count += 1
            if on_demand_w > env.power_budget_w:
                overloaded_utils.append(min(200.0, (res.total_allocated_power_w / env.power_budget_w) * 100.0))

            # Update episode-based Rule Satisfaction & Waiting Time for non-conflicting rules
            sel_set = set(res.selected_rules)
            rej_set = set(res.rejected_by_conflict)
            for r in rules:
                rid = r.rule_id
                if rid not in tracked_on_rules or rid in rej_set:
                    continue
                if rid in sel_set:
                    if rid in active_episodes:
                        start_t, _deadline = active_episodes.pop(rid)
                        wmin = (env.timestamp - start_t) / 60.0
                        wait_times_min.append(wmin)
                        max_wait_observed = max(max_wait_observed, wmin)
                        episode_satisfied += 1
                    else:
                        episode_total += 1
                        episode_satisfied += 1
                        wait_times_min.append(0.0)
                else:
                    if rid not in active_episodes:
                        window_s = 30 * 60 if rid == "C_WH_ON" else 15 * 60
                        active_episodes[rid] = (env.timestamp, env.timestamp + window_s)
                        episode_total += 1
                    else:
                        start_t, deadline_t = active_episodes[rid]
                        cur_w = (env.timestamp - start_t) / 60.0
                        max_wait_observed = max(max_wait_observed, cur_w)
                        if env.timestamp >= deadline_t:
                            active_episodes.pop(rid)
                            wait_times_min.append(cur_w)

            # Check queued WaterHeater served via Waiting Queue even if not re-triggered
            if "C_WH_ON" in sel_set and "C_WH_ON" in active_episodes:
                start_t, _deadline = active_episodes.pop("C_WH_ON")
                wmin = (env.timestamp - start_t) / 60.0
                wait_times_min.append(wmin)
                max_wait_observed = max(max_wait_observed, wmin)
                episode_satisfied += 1

            # Close episodes whose demand ended naturally without conflict
            active_rids = set(cur_rids)
            if method == "proposed":
                active_rids |= {qv.rule.rule_id for qv in res.waiting_queue}
            for rid in list(active_episodes.keys()):
                if rid not in active_rids:
                    start_t, _deadline = active_episodes.pop(rid)
                    wmin = (env.timestamp - start_t) / 60.0
                    wait_times_min.append(wmin)
                    max_wait_observed = max(max_wait_observed, wmin)

            pwr_series.append(round(res.total_allocated_power_w, 1))

            # Closed-loop thermal / humidity / CO2 / water-heater tank update (1 minute step)
            ac_on = states.get("AC", DeviceState()).normalized_state() == "ON"
            heater_on = states.get("Heater", DeviceState()).normalized_state() == "ON"
            dehum_on = states.get("Dehumidifier", DeviceState()).normalized_state() == "ON"
            vent_on = states.get("Ventilation", DeviceState()).normalized_state() == "ON"
            wh_on = states.get("WaterHeater", DeviceState()).normalized_state() == "ON"

            indoor_temp += 0.14 * (env.temp_sensor_c - indoor_temp)
            if ac_on:
                indoor_temp -= 0.42
            if heater_on:
                indoor_temp += 0.40
            indoor_temp = max(19.0, min(38.0, indoor_temp))

            indoor_hum += 0.12 * (env.humidity_pct - indoor_hum)
            if dehum_on:
                indoor_hum -= 1.6
            if ac_on:
                indoor_hum -= 0.6
            indoor_hum = max(35.0, min(95.0, indoor_hum))

            indoor_co2 += 0.15 * (env.co2_ppm - indoor_co2)
            if vent_on:
                indoor_co2 -= 65.0
            indoor_co2 = max(400.0, min(1800.0, indoor_co2))

            if wh_on:
                water_temp_c = min(56.0, water_temp_c + 1.8)
            else:
                water_temp_c = max(44.0, water_temp_c - 0.02)

        # Flush any still-open demand episodes at end of 24h window
        end_ts = trace[-1].timestamp
        for rid, (start_t, _deadline) in active_episodes.items():
            wmin = (end_ts - start_t) / 60.0
            wait_times_min.append(wmin)
            max_wait_observed = max(max_wait_observed, wmin)

        nonzero_waits = [w for w in wait_times_min if w > 0.0]
        metrics[method] = {
            "label": label,
            "conflict_rate_pct": round((total_conflicts / max(1, total_triggered)) * 100.0, 2),
            "latency_mean_ms": round(float(np.mean(latencies)), 3),
            "latency_p95_ms": round(float(np.percentile(latencies, 95)), 3),
            "state_switching_total": int(total_switches),
            "state_switching_per_hr": round(total_switches / (steps / 60.0), 2),
            "rule_satisfaction_pct": round((episode_satisfied / max(1, episode_total)) * 100.0, 2),
            "resource_utilization_pct": round(float(np.mean(overloaded_utils)) if overloaded_utils else 0.0, 2),
            "overload_count": int(overload_count),
            "waiting_time_mean_min": round(float(np.mean(nonzero_waits)) if nonzero_waits else 0.0, 2),
            "waiting_time_max_min": round(float(max_wait_observed), 2),
            "overloaded_steps": len(overloaded_utils),
        }
        power_traces[method] = pwr_series

    return {
        "steps": steps,
        "power_budget_w": power_budget_w,
        "metrics": metrics,
        "hours": hours,
        "power_traces": power_traces,
    }


def run_scenario_d(
    sizes: tuple[int, ...] = (5, 10, 20, 30, 50, 100, 120),
    trials: int = 12,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Scalability stress test across N rules measuring mean/P95 decision latency."""
    engine = _make_engine("proposed")
    engine.warmup()
    rows: list[dict[str, Any]] = []
    for n in sizes:
        lat_proposed: list[float] = []
        lat_greedy: list[float] = []
        solver_modes: set[str] = set()
        for t in range(trials):
            devices, rules, budget = generate_scalability_instance(
                num_rules=n, seed=seed + n * 100 + t, power_budget_w=5000.0
            )
            req = CoordinationRequest(
                timestamp=1000 + t,
                power_budget_w=budget,
                current_device_states=devices,
                triggered_rules=rules,
            )
            rp = engine.coordinate(req, method="proposed", use_internal_queue=False)
            rg = engine.coordinate(req, method="greedy_ratio", use_internal_queue=False)
            lat_proposed.append(rp.decision_latency_ms)
            lat_greedy.append(rg.decision_latency_ms)
            solver_modes.add(rp.solver_used)

        rows.append(
            {
                "num_rules": n,
                "proposed_mean_ms": round(float(np.mean(lat_proposed)), 3),
                "proposed_p95_ms": round(float(np.percentile(lat_proposed, 95)), 3),
                "greedy_mean_ms": round(float(np.mean(lat_greedy)), 3),
                "greedy_p95_ms": round(float(np.percentile(lat_greedy, 95)), 3),
                "solver_used": ",".join(sorted(solver_modes)),
            }
        )
    return rows


def run_all() -> dict[str, Any]:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    res_a = run_scenario_a()
    res_b_3000 = run_scenario_b(power_budget_w=3000.0)
    res_b_2000 = run_scenario_b(power_budget_w=2000.0)
    res_c = run_scenario_c(steps=1440, power_budget_w=3000.0, seed=42)
    res_d = run_scenario_d()

    summary = {
        "scenario_a": res_a,
        "scenario_b_3000w": res_b_3000,
        "scenario_b_2000w": res_b_2000,
        "scenario_c": res_c["metrics"],
        "scenario_d": res_d,
        "trace_sample": {
            # Downsample every 10 min (144 points) for crisp dashboard Chart.js rendering
            "hours": res_c["hours"][::10],
            "power_budget_w": res_c["power_budget_w"],
            "fcfs": res_c["power_traces"]["fcfs"][::10],
            "static_ilp": res_c["power_traces"]["static_ilp"][::10],
            "proposed": res_c["power_traces"]["proposed"][::10],
        },
    }

    summary_path = RESULTS_DIR / "benchmark_summary.json"
    with summary_path.open("w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)

    # Full 1,440-step trace for high-resolution matplotlib plots
    trace_path = RESULTS_DIR / "scenario_c_trace.json"
    with trace_path.open("w", encoding="utf-8") as fh:
        json.dump(res_c, fh)

    # CSV table of Scenario C 6 metrics x 5 baselines
    csv_path = RESULTS_DIR / "benchmark_metrics.csv"
    fieldnames = [
        "method",
        "label",
        "conflict_rate_pct",
        "latency_mean_ms",
        "latency_p95_ms",
        "state_switching_total",
        "state_switching_per_hr",
        "rule_satisfaction_pct",
        "resource_utilization_pct",
        "overload_count",
        "waiting_time_mean_min",
        "waiting_time_max_min",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for method, _ in BASELINES:
            row = {"method": method}
            row.update({k: res_c["metrics"][method][k] for k in fieldnames if k != "method"})
            writer.writerow(row)

    print("=== Scenario A: Lab 7 Semantic Conflict ===")
    for m, d in res_a.items():
        print(
            f"  {d['label']:22s} | sel={d['selected_rules']} | W={d['selected_weight']:4.1f} | "
            f"HTTP={d['http_commands']} | conflict={d['conflict_rate_pct']:5.1f}%"
        )

    print("\n=== Scenario B: Smart Classroom (3,000 W) ===")
    for m, d in res_b_3000.items():
        print(
            f"  {d['label']:22s} | sel={d['selected_rules']} | W={d['selected_weight']:4.1f} | "
            f"P={d['power_w']:6.0f} W | overload={d['overload']}"
        )

    print("\n=== Scenario C: 24h Smart Classroom (1,440 steps) ===")
    header = (
        f"  {'Method':22s} | {'Conf%':>5s} | {'Lat(ms)':>7s} | {'P95':>6s} | "
        f"{'Sw/hr':>5s} | {'Sat%':>5s} | {'Util%':>5s} | {'Ovl':>3s} | {'W_avg':>5s} | {'W_max':>5s}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for m, _ in BASELINES:
        d = res_c["metrics"][m]
        print(
            f"  {d['label']:22s} | {d['conflict_rate_pct']:5.1f} | {d['latency_mean_ms']:7.2f} | "
            f"{d['latency_p95_ms']:6.2f} | {d['state_switching_per_hr']:5.1f} | "
            f"{d['rule_satisfaction_pct']:5.1f} | {d['resource_utilization_pct']:5.1f} | "
            f"{d['overload_count']:3d} | {d['waiting_time_mean_min']:5.2f} | {d['waiting_time_max_min']:5.2f}"
        )

    print("\n=== Scenario D: Scalability Latency (ms) ===")
    for row in res_d:
        print(
            f"  N={row['num_rules']:3d} | Proposed mean={row['proposed_mean_ms']:6.2f} ms "
            f"(P95={row['proposed_p95_ms']:6.2f} ms) | Greedy={row['greedy_mean_ms']:5.2f} ms | "
            f"solver={row['solver_used']}"
        )

    print(f"\nSaved results to {RESULTS_DIR}")
    return summary


if __name__ == "__main__":
    run_all()
