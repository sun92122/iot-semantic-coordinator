"""FastAPI Sidecar Server exposing POST /api/v1/coordinate and Dashboard endpoints."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from coordinator.conflict_graph import (
    DEFAULT_SEMANTIC_CONFLICTS,
    conflict_type,
    export_rule_conflict_graph,
)
from coordinator.models import (
    DEFAULT_DEVICE_POWERS,
    CoordinationConfig,
    CoordinationDetailResult,
    CoordinationRequest,
    CoordinationResponse,
    DeviceState,
    DispatchCommand,
    Rule,
)
from coordinator.om2m_bridge import OM2MBridge, probe_om2m
from coordinator.om2m_config import OM2MConfigUpdate, load_om2m_config
from coordinator.queue_manager import ActionDispatcherPy, CoordinationEngine
from simulator.scenarios import (
    make_classroom_device_states,
    scenario_3_semantic_and_dedup,
    scenario_4_safety_override_vs_aging,
    scenario_5_thrashing_cooldown_trace,
    scenario_a_lab7_conflict,
    scenario_b_classroom_budget,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_STATIC_DIR = PROJECT_ROOT / "dashboard" / "static"
BENCHMARK_RESULTS_DIR = PROJECT_ROOT / "simulator" / "results"
BENCHMARK_FIGURES_DIR = BENCHMARK_RESULTS_DIR / "figures"

VALID_MODES: tuple[str, ...] = (
    "fcfs",
    "static_priority",
    "greedy_ratio",
    "static_ilp",
    "proposed",
)
MODE_LABELS: dict[str, str] = {
    "fcfs": "FCFS (Lab 7)",
    "static_priority": "Static Priority + CG",
    "greedy_ratio": "Greedy (W/p) + CG",
    "static_ilp": "Static-Weight ILP",
    "proposed": "Proposed (Ours)",
}
DEVICE_ZH_LABELS: dict[str, str] = {
    "AC": "冷氣 AC",
    "Ventilation": "換氣 Ventilation",
    "Dehumidifier": "除濕機 Dehum.",
    "Lamp": "照明 Lamp",
    "WaterHeater": "熱水器 Heater",
    "Window": "窗戶 Window",
    "Heater": "暖氣 SpaceHeat",
}
SCENARIO_META: dict[str, dict[str, str]] = {
    "1": {
        "title": "劇本 1｜Lab 7 直接語意衝突",
        "subtitle": "32°C、85% 濕度、無人與超限同時觸發，消解 AC ON/OFF 互斥閃爍",
    },
    "2": {
        "title": "劇本 2｜智慧教室 3,000 W 滿載與省電平手",
        "subtitle": "總需求 4,300 W，同為權重 24 時嚴格挑選省電 500 W 之組合 (2,300 W vs 2,800 W)",
    },
    "3": {
        "title": "劇本 3｜跨裝置語意拮抗與雙 AC 聚合去重",
        "subtitle": "R1/R2 雙重觸發 AC ON 僅計費一次 1,500 W，並排除開窗與暖氣語意衝突",
    },
    "4": {
        "title": "劇本 4｜久等 60 分鐘老化 vs 安全規則絕對覆寫",
        "subtitle": "有界老化 F(60)≈0.998 絕不壓過過載保護 R_SAFE (M_safe = +5.0)",
    },
    "5": {
        "title": "劇本 5｜門檻震盪防抖動與安全破鎖",
        "subtitle": "26.5°C 門檻上下雜訊 6 分鐘：冷卻鎖定抑制無謂開關，突發過載立即破鎖",
    },
}

# Shared sidecar engine & configurable Eclipse OM2M bridge
api_engine = CoordinationEngine(auto_warmup=True)
om2m_config = load_om2m_config()
om2m_bridge = OM2MBridge(config=om2m_config, engine=api_engine)


def _make_demo_engine(mode: str) -> CoordinationEngine:
    if mode == "proposed":
        cfg = CoordinationConfig(
            alpha=0.50,
            beta=0.30,
            gamma=0.20,
            kappa=0.1,
            power_tie_break_eps=1e-5,
            switching_penalty_lambda=0.05,
            cooldown_seconds=300,
        )
    else:
        cfg = CoordinationConfig(
            power_tie_break_eps=0.0,
            switching_penalty_lambda=0.0,
            cooldown_seconds=0,
        )
    return CoordinationEngine(config=cfg, auto_warmup=False)


def _build_method_comparison(
    states: dict[str, DeviceState],
    rules: list[Any],
    budget: float,
    timestamp: int,
    external_wait_minutes: Optional[dict[str, float]] = None,
) -> list[dict[str, Any]]:
    """Run all 5 baselines dynamically on the same scenario for side-by-side display."""
    rows: list[dict[str, Any]] = []
    req = CoordinationRequest(
        timestamp=timestamp,
        power_budget_w=budget,
        current_device_states=states,
        triggered_rules=rules,
    )
    raw_results: dict[str, CoordinationDetailResult] = {}
    for m in VALID_MODES:
        eng = _make_demo_engine(m)
        raw_results[m] = eng.coordinate(
            req,
            method=m,
            use_internal_queue=False,
            external_wait_minutes=(external_wait_minutes if m == "proposed" else None),
        )

    prop_power = raw_results["proposed"].total_allocated_power_w
    prop_weight = raw_results["proposed"].selected_total_weight

    for m in VALID_MODES:
        r = raw_results[m]
        note = "最佳平衡解"
        if r.conflict_count > 0:
            note = f"衝突 {r.conflict_count} 次"
        elif r.overload:
            note = f"過載 +{r.total_allocated_power_w - budget:.0f} W"
        elif m != "proposed":
            if r.selected_total_weight + 1e-6 < prop_weight:
                note = f"權重較低 ({r.selected_total_weight:.1f})"
            elif r.total_allocated_power_w > prop_power + 1e-6:
                note = f"多耗電 +{r.total_allocated_power_w - prop_power:.0f} W"
            elif set(r.selected_rules) == set(raw_results["proposed"].selected_rules):
                note = "同選中集合"
            else:
                note = "次優權衡"
        rows.append(
            {
                "method": m,
                "label": MODE_LABELS[m],
                "selected_rules": r.selected_rules,
                "queued_rules": r.queued_by_resource,
                "rejected_by_conflict": r.rejected_by_conflict,
                "selected_weight": round(r.selected_total_weight, 2),
                "power_w": round(r.total_allocated_power_w, 1),
                "overload": bool(r.overload),
                "conflict_count": int(r.conflict_count),
                "http_commands": len(r.dispatch_commands),
                "latency_ms": r.decision_latency_ms,
                "highlight_note": note,
            }
        )
    return rows


def _run_thrashing_simulation(
    timestamp: int,
    power_budget_w: float,
) -> tuple[dict[str, Any], dict[str, tuple[CoordinationDetailResult, dict[str, DeviceState]]]]:
    """Run Scenario 5 6-step jitter trace through real engines for comparison."""
    init_states, steps, budget = scenario_5_thrashing_cooldown_trace(
        timestamp=timestamp, power_budget_w=power_budget_w
    )
    tracked = ("fcfs", "static_ilp", "proposed")
    engines = {m: _make_demo_engine(m) for m in tracked}
    cur_states = {
        m: {k: v.model_copy(deep=True) for k, v in init_states.items()}
        for m in tracked
    }
    switches = {m: 0 for m in tracked}
    last_step_out: dict[str, tuple[CoordinationDetailResult, dict[str, DeviceState]]] = {}
    timeline: list[dict[str, Any]] = []

    for st in steps:
        row: dict[str, Any] = {
            "step": st["step"],
            "offset_s": st["offset_s"],
            "temp_c": st["temp_c"],
            "overload_event": st["overload_event"],
            "note": st["note"],
            "methods": {},
        }
        for m in tracked:
            req = CoordinationRequest(
                timestamp=st["timestamp"],
                power_budget_w=budget,
                current_device_states=cur_states[m],
                triggered_rules=st["rules"],
            )
            res = engines[m].coordinate(req, method=m, use_internal_queue=False)
            cur_states[m] = res.updated_device_states
            switches[m] += res.state_switches
            ac_state = res.updated_device_states["AC"].normalized_state()

            if st["overload_event"] and ac_state == "OFF":
                status_tag = "SAFE OVERRIDE"
            elif m == "proposed" and res.queued_by_resource and not res.selected_rules:
                status_tag = "LOCKED"
            elif res.state_switches > 0:
                status_tag = "SWITCH"
            else:
                status_tag = "HOLD"

            row["methods"][m] = {
                "ac_state": ac_state,
                "switched": bool(res.state_switches > 0),
                "power_w": round(res.total_allocated_power_w, 1),
                "status_tag": status_tag,
                "selected_rules": res.selected_rules,
                "queued_rules": res.queued_by_resource,
            }
            last_step_out[m] = (res, cur_states[m])
        timeline.append(row)

    payload = {
        "cooldown_seconds": 300,
        "switching_penalty_lambda": 0.05,
        "threshold_c": 26.5,
        "summary_switches": switches,
        "timeline": timeline,
    }
    return payload, last_step_out


class DemoSession:
    """Stateful session driving the live Web Demo Dashboard via the real CoordinationEngine."""

    def __init__(self) -> None:
        self.engine = CoordinationEngine(auto_warmup=True)
        self.timestamp: int = 1733804254
        self.mode: str = "proposed"  # one of VALID_MODES
        self.power_budget_w: float = 3000.0
        self.temperature_c: float = 33.0
        self.humidity_pct: float = 85.0
        self.mock_om2m: bool = True
        self.active_scenario: Optional[str] = None
        self.device_states: dict[str, DeviceState] = make_classroom_device_states(
            on_devices=set(), timestamp=self.timestamp
        )
        self.last_result: Optional[CoordinationDetailResult] = None
        self.http_log: list[dict[str, Any]] = []
        self.raw_http_count: int = 0
        self.dispatched_http_count: int = 0
        self.virtual_elapsed_min: int = 0
        self.method_comparison: list[dict[str, Any]] = []
        self.thrashing_comparison: Optional[dict[str, Any]] = None
        self.manual_override: bool = False
        self.manual_feedback: Optional[dict[str, str]] = None
        self.scenario_rules: list[Rule] = []
        self.scenario_external_wait: Optional[dict[str, float]] = None
        self.manual_rules: dict[str, Rule] = {}

    def reset(self, keep_settings: bool = True) -> dict[str, Any]:
        self.engine.reset()
        self.timestamp = 1733804254
        self.virtual_elapsed_min = 0
        self.active_scenario = None
        self.last_result = None
        self.http_log = []
        self.raw_http_count = 0
        self.dispatched_http_count = 0
        self.method_comparison = []
        self.thrashing_comparison = None
        self.manual_override = False
        self.manual_feedback = None
        self.scenario_rules = []
        self.scenario_external_wait = None
        self.manual_rules = {}
        if not keep_settings:
            self.mode = "proposed"
            self.power_budget_w = 3000.0
            self.temperature_c = 33.0
        self.device_states = make_classroom_device_states(
            on_devices=set(), timestamp=self.timestamp
        )
        return self.snapshot()

    def _dispatch_to_om2m(self, cmds: list[DispatchCommand]) -> None:
        """Send oneM2M CIN POSTs to configured Eclipse OM2M CSE or record simulated HTTP logs."""
        target_cse = om2m_config.actuator_target_cse
        origin = om2m_config.effective_origin(target_cse)
        for cmd in cmds:
            url = om2m_config.actuator_data_url(cmd.target_device, cse=target_cse)
            payload = {
                "m2m:cin": {
                    "cnf": "text/plain:0",
                    "con": f'{{"device":"{cmd.target_device}","action":"{cmd.action}","ts":{self.timestamp}}}',
                }
            }
            if self.mock_om2m:
                self.http_log.insert(
                    0,
                    {
                        "ts": self.timestamp,
                        "method": "POST",
                        "url": url,
                        "device": cmd.target_device,
                        "action": cmd.action,
                        "mode": "MOCK",
                        "status": "201 Created (Mock)",
                        "body": payload["m2m:cin"]["con"],
                    },
                )
            else:
                try:
                    data = json.dumps(payload).encode("utf-8")
                    req = urllib.request.Request(
                        url,
                        data=data,
                        method="POST",
                        headers={
                            "Content-Type": "application/json;ty=4",
                            "X-M2M-Origin": origin,
                        },
                    )
                    with urllib.request.urlopen(req, timeout=om2m_config.timeout_sec) as resp:
                        status_text = f"{resp.status} OK (Live OM2M)"
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    status_text = f"Fallback Mock (OM2M unreachable: {type(exc).__name__})"
                self.http_log.insert(
                    0,
                    {
                        "ts": self.timestamp,
                        "method": "POST",
                        "url": url,
                        "device": cmd.target_device,
                        "action": cmd.action,
                        "mode": "LIVE",
                        "status": status_text,
                        "body": payload["m2m:cin"]["con"],
                    },
                )
        self.http_log = self.http_log[:60]

    def run_scenario(
        self,
        scenario_id: str,
        mode: Optional[str] = None,
        power_budget_w: Optional[float] = None,
        temperature_c: Optional[float] = None,
        mock_om2m: Optional[bool] = None,
    ) -> dict[str, Any]:
        if mode in VALID_MODES:
            self.mode = mode
        if power_budget_w is not None:
            self.power_budget_w = float(power_budget_w)
        if temperature_c is not None:
            self.temperature_c = float(temperature_c)
        if mock_om2m is not None:
            self.mock_om2m = bool(mock_om2m)

        # Fresh scenario execution resets queue, elapsed clock & comparison traces
        self.engine = _make_demo_engine(self.mode)
        self.virtual_elapsed_min = 0
        self.thrashing_comparison = None
        self.manual_override = False
        self.manual_feedback = None
        self.scenario_rules = []
        self.scenario_external_wait = None
        self.manual_rules = {}
        external_wait: Optional[dict[str, float]] = None

        if scenario_id in ("1", "scenario1", "a", "conflict"):
            temp_val = temperature_c if temperature_c is not None else 32.0
            self.temperature_c = float(temp_val)
            states, rules, budget = scenario_a_lab7_conflict(
                timestamp=self.timestamp,
                temperature_c=self.temperature_c,
                humidity_pct=self.humidity_pct,
                power_budget_w=self.power_budget_w,
            )
            self.active_scenario = "1"
        elif scenario_id in ("2", "scenario2", "b", "budget"):
            temp_val = temperature_c if temperature_c is not None else 33.0
            self.temperature_c = float(temp_val)
            states, rules, budget = scenario_b_classroom_budget(
                timestamp=self.timestamp,
                power_budget_w=self.power_budget_w,
                temperature_c=self.temperature_c,
            )
            self.active_scenario = "2"
        elif scenario_id in ("3", "scenario3", "semantic", "dedup"):
            temp_val = temperature_c if temperature_c is not None else 34.0
            self.temperature_c = float(temp_val)
            budget_val = float(power_budget_w) if power_budget_w is not None else 2000.0
            self.power_budget_w = budget_val
            states, rules, budget = scenario_3_semantic_and_dedup(
                timestamp=self.timestamp,
                power_budget_w=budget_val,
                temperature_c=self.temperature_c,
            )
            self.active_scenario = "3"
        elif scenario_id in ("4", "scenario4", "4_safety", "safety"):
            budget_val = float(power_budget_w) if power_budget_w is not None else 3000.0
            self.power_budget_w = budget_val
            states, rules, budget, external_wait = scenario_4_safety_override_vs_aging(
                timestamp=self.timestamp,
                wait_minutes=60.0,
                power_budget_w=budget_val,
            )
            self.virtual_elapsed_min = 60
            self.active_scenario = "4"
        elif scenario_id in ("5", "scenario5", "5_thrashing", "thrashing"):
            budget_val = float(power_budget_w) if power_budget_w is not None else 3000.0
            self.power_budget_w = budget_val
            self.active_scenario = "5"
            thrash_payload, step_outs = _run_thrashing_simulation(
                timestamp=self.timestamp,
                power_budget_w=budget_val,
            )
            self.thrashing_comparison = thrash_payload
            # Pick display result matching selected mode (fallback to proposed if greedy/static_priority)
            display_key = self.mode if self.mode in step_outs else "proposed"
            result, updated_states = step_outs[display_key]
            self.device_states = updated_states
            self.last_result = result
            _, s5_steps, _ = scenario_5_thrashing_cooldown_trace(
                timestamp=self.timestamp, power_budget_w=budget_val
            )
            self.scenario_rules = list(s5_steps[-1]["rules"]) if s5_steps else []
            self.scenario_external_wait = None
            self.raw_http_count = len(thrash_payload["timeline"])
            self.dispatched_http_count = thrash_payload["summary_switches"].get(display_key, 0)
            self.method_comparison = [
                {
                    "method": "fcfs",
                    "label": MODE_LABELS["fcfs"],
                    "selected_rules": ["R_AC_ON", "R_SAFE"],
                    "queued_rules": [],
                    "rejected_by_conflict": [],
                    "selected_weight": step_outs["fcfs"][0].selected_total_weight,
                    "power_w": step_outs["fcfs"][0].total_allocated_power_w,
                    "overload": step_outs["fcfs"][0].overload,
                    "conflict_count": step_outs["fcfs"][0].conflict_count,
                    "http_commands": thrash_payload["summary_switches"]["fcfs"],
                    "latency_ms": step_outs["fcfs"][0].decision_latency_ms,
                    "highlight_note": f"抖動切換 {thrash_payload['summary_switches']['fcfs']} 次",
                },
                {
                    "method": "static_ilp",
                    "label": MODE_LABELS["static_ilp"],
                    "selected_rules": step_outs["static_ilp"][0].selected_rules,
                    "queued_rules": step_outs["static_ilp"][0].queued_by_resource,
                    "rejected_by_conflict": step_outs["static_ilp"][0].rejected_by_conflict,
                    "selected_weight": round(step_outs["static_ilp"][0].selected_total_weight, 2),
                    "power_w": step_outs["static_ilp"][0].total_allocated_power_w,
                    "overload": step_outs["static_ilp"][0].overload,
                    "conflict_count": 0,
                    "http_commands": thrash_payload["summary_switches"]["static_ilp"],
                    "latency_ms": step_outs["static_ilp"][0].decision_latency_ms,
                    "highlight_note": f"抖動切換 {thrash_payload['summary_switches']['static_ilp']} 次",
                },
                {
                    "method": "proposed",
                    "label": MODE_LABELS["proposed"],
                    "selected_rules": step_outs["proposed"][0].selected_rules,
                    "queued_rules": step_outs["proposed"][0].queued_by_resource,
                    "rejected_by_conflict": step_outs["proposed"][0].rejected_by_conflict,
                    "selected_weight": round(step_outs["proposed"][0].selected_total_weight, 2),
                    "power_w": step_outs["proposed"][0].total_allocated_power_w,
                    "overload": step_outs["proposed"][0].overload,
                    "conflict_count": 0,
                    "http_commands": thrash_payload["summary_switches"]["proposed"],
                    "latency_ms": step_outs["proposed"][0].decision_latency_ms,
                    "highlight_note": f"僅 {thrash_payload['summary_switches']['proposed']} 次（含安全破鎖）",
                },
            ]
            self._dispatch_to_om2m(result.dispatch_commands)
            return self.snapshot()
        else:
            raise HTTPException(status_code=404, detail=f"Unknown scenario_id: {scenario_id}")

        req = CoordinationRequest(
            timestamp=self.timestamp,
            power_budget_w=budget,
            current_device_states=states,
            triggered_rules=rules,
        )
        result = self.engine.coordinate(
            req,
            method=self.mode,
            use_internal_queue=(self.mode == "proposed"),
            external_wait_minutes=(external_wait if self.mode == "proposed" else None),
        )
        self.device_states = result.updated_device_states
        self.last_result = result
        self.scenario_rules = list(rules)
        self.scenario_external_wait = dict(external_wait) if external_wait else None
        self.method_comparison = _build_method_comparison(
            states, rules, budget, self.timestamp, external_wait_minutes=external_wait
        )

        self.raw_http_count = result.raw_command_count
        self.dispatched_http_count = len(result.dispatch_commands)
        self._dispatch_to_om2m(result.dispatch_commands)
        return self.snapshot()

    def fast_forward(self, minutes: int = 5) -> dict[str, Any]:
        prev_res = self.last_result
        self.timestamp += int(minutes) * 60
        self.virtual_elapsed_min += int(minutes)
        req = CoordinationRequest(
            timestamp=self.timestamp,
            power_budget_w=self.power_budget_w,
            current_device_states=self.device_states,
            triggered_rules=[],
        )
        result = self.engine.coordinate(req, method="proposed", use_internal_queue=True)
        self.device_states = result.updated_device_states

        # During a pure aging tick where running appliances stay ON and queued rules
        # don't fit yet, preserve previous selected_rules / weight and update live W(t)
        # labels on the conflict graph so the UI never blanks out mid-Act 3.
        if prev_res is not None and not result.selected_rules and result.waiting_queue:
            q_map = {qv.rule.rule_id: qv for qv in result.waiting_queue}
            updated_nodes: list[dict[str, Any]] = []
            for node in prev_res.graph_nodes:
                n_copy = dict(node)
                rid = n_copy.get("rule_id")
                if rid in q_map:
                    qv = q_map[rid]
                    n_copy["weight"] = qv.current_weight
                    n_copy["label"] = (
                        f"{rid}\n{qv.rule.target_device} {qv.rule.normalized_action()}\n"
                        f"W={qv.current_weight:.2f}"
                    )
                    n_copy["status"] = "queued"
                updated_nodes.append(n_copy)

            result.selected_rules = list(prev_res.selected_rules)
            result.selected_total_weight = prev_res.selected_total_weight
            result.graph_nodes = updated_nodes
            result.graph_edges = list(prev_res.graph_edges)

        self.last_result = result
        if result.actual_dispatched_commands:
            self.dispatched_http_count += len(result.actual_dispatched_commands)
            self._dispatch_to_om2m(result.actual_dispatched_commands)
        return self.snapshot()

    def release_device(self, device: str = "AC") -> dict[str, Any]:
        if device not in self.device_states:
            self.device_states[device] = DeviceState(
                state="OFF", power_w=DEFAULT_DEVICE_POWERS.get(device, 0.0), last_switch_ts=self.timestamp
            )
        prev_state = self.device_states[device].normalized_state()
        self.device_states[device].state = "OFF"
        self.device_states[device].last_switch_ts = self.timestamp
        if prev_state == "ON":
            self._dispatch_to_om2m([DispatchCommand(target_device=device, action="OFF")])

        # Event-driven re-evaluation immediately after power release
        req = CoordinationRequest(
            timestamp=self.timestamp,
            power_budget_w=self.power_budget_w,
            current_device_states=self.device_states,
            triggered_rules=[],
        )
        result = self.engine.coordinate(req, method="proposed", use_internal_queue=True)
        self.device_states = result.updated_device_states
        self.last_result = result
        if result.actual_dispatched_commands:
            self.dispatched_http_count += len(result.actual_dispatched_commands)
            self._dispatch_to_om2m(result.actual_dispatched_commands)
        return self.snapshot()

    def _build_scenario_manual_graph(
        self,
        states: dict[str, DeviceState],
        extra_rules: list[Rule],
        explicit_conflicts: set[str],
        explicit_queued: set[str],
        rule_weights: dict[str, float],
        waiting_queue: list[Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Keep all active scenario rules + manual overrides visible on the conflict graph."""
        base_weights = dict(self.last_result.rule_weights) if self.last_result else {}
        base_weights.update(rule_weights)
        q_map = {qv.rule.rule_id: float(qv.current_weight) for qv in waiting_queue}
        for q_id, q_w in q_map.items():
            base_weights[q_id] = q_w

        combined: list[Rule] = []
        seen: set[str] = set()
        for r in list(self.scenario_rules) + list(self.manual_rules.values()) + list(extra_rules):
            if r.rule_id not in seen:
                combined.append(r)
                seen.add(r.rule_id)
        for qv in waiting_queue:
            if qv.rule.rule_id not in seen:
                combined.append(qv.rule)
                seen.add(qv.rule.rule_id)

        active_pairs = [
            (d, st.normalized_state())
            for d, st in states.items()
            if st.normalized_state() in ("ON", "OPEN")
        ]

        sel: set[str] = set()
        rej: set[str] = set()
        que: set[str] = set()
        # Pass 1: classify explicitly conflicted, queued, and currently active rules
        for r in combined:
            rid = r.rule_id
            act = r.normalized_action()
            cur = states[r.target_device].normalized_state() if r.target_device in states else ("CLOSE" if r.target_device == "Window" else "OFF")
            if rid in explicit_conflicts:
                rej.add(rid)
            elif rid in explicit_queued or rid in q_map:
                que.add(rid)
            elif cur == act:
                sel.add(rid)
        # Pass 2: mark remaining inactive rules as conflict if opposed by any active device or selected manual override
        for r in combined:
            rid = r.rule_id
            if rid in sel or rid in rej or rid in que:
                continue
            act = r.normalized_action()
            has_conf = any(
                conflict_type((r.target_device, act), (od, oa), DEFAULT_SEMANTIC_CONFLICTS) is not None
                for od, oa in active_pairs
                if not (od == r.target_device and oa == act)
            ) or any(
                conflict_type((r.target_device, act), (mr.target_device, mr.normalized_action()), DEFAULT_SEMANTIC_CONFLICTS) is not None
                for mr in self.manual_rules.values()
                if mr.rule_id in sel and mr.rule_id != rid
            )
            if has_conf:
                rej.add(rid)

        return export_rule_conflict_graph(combined, base_weights, sel, rej, que)

    def _build_manual_graph(
        self,
        states: dict[str, DeviceState],
        extra_rules: list[Rule],
        selected_ids: set[str],
        rejected_ids: set[str],
        queued_ids: set[str],
        rule_weights: dict[str, float],
        waiting_queue: list[Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Build a rule-level conflict graph showing active devices, manual request, and queue."""
        if self.scenario_rules:
            return self._build_scenario_manual_graph(
                states,
                extra_rules,
                rejected_ids,
                queued_ids,
                rule_weights,
                waiting_queue,
            )
        graph_rules: list[Rule] = []
        weights: dict[str, float] = dict(rule_weights)
        sel: set[str] = set(selected_ids)
        rej: set[str] = set(rejected_ids)
        que: set[str] = set(queued_ids)
        seen_rule_ids: set[str] = set()
        active_devices_covered = {r.target_device for r in extra_rules if r.rule_id in sel}

        for dev, st in states.items():
            act = st.normalized_state()
            if act in ("ON", "OPEN") and dev not in active_devices_covered:
                rid = f"ACTIVE_{dev.upper()}"
                pwr = st.power_w if act == "ON" else 0.0
                lbl = DEVICE_ZH_LABELS.get(dev, dev)
                graph_rules.append(
                    Rule(
                        rule_id=rid,
                        target_device=dev,
                        action=act,
                        power_w=st.power_w,
                        base_priority=0.80,
                        is_boolean_sensor=True,
                        description=f"現行運行中：{lbl} {act} ({int(round(pwr)):,} W)",
                    )
                )
                weights[rid] = 1.0
                sel.add(rid)
                seen_rule_ids.add(rid)

        for r in extra_rules:
            if r.rule_id not in seen_rule_ids:
                graph_rules.append(r)
                seen_rule_ids.add(r.rule_id)

        for qv in waiting_queue:
            qr = qv.rule
            if qr.rule_id not in seen_rule_ids:
                graph_rules.append(qr)
                weights[qr.rule_id] = float(qv.current_weight)
                que.add(qr.rule_id)
                seen_rule_ids.add(qr.rule_id)

        return export_rule_conflict_graph(graph_rules, weights, sel, rej, que)

    def _active_power_from_states(self, states: dict[str, DeviceState]) -> float:
        return float(
            sum(st.power_w for st in states.values() if st.normalized_state() == "ON")
        )

    def toggle_device(
        self,
        device: str,
        target_state: Optional[str] = None,
    ) -> dict[str, Any]:
        """Manually toggle a device while enforcing power budget, conflict graph, and queue rules."""
        dev = (device or "").strip()
        if dev not in DEFAULT_DEVICE_POWERS and dev not in self.device_states:
            raise HTTPException(status_code=400, detail=f"Unknown device: {dev}")

        if dev not in self.device_states:
            self.device_states[dev] = DeviceState(
                state=("CLOSE" if dev == "Window" else "OFF"),
                power_w=DEFAULT_DEVICE_POWERS.get(dev, 0.0),
                last_switch_ts=0,
            )

        cur_state = self.device_states[dev].normalized_state()
        if target_state:
            tgt = target_state.strip().upper()
        elif dev == "Window":
            tgt = "CLOSE" if cur_state == "OPEN" else "OPEN"
        else:
            tgt = "OFF" if cur_state == "ON" else "ON"

        dev_label = DEVICE_ZH_LABELS.get(dev, dev)
        dev_power = float(self.device_states[dev].power_w)
        self.manual_override = True
        self.thrashing_comparison = None
        self.method_comparison = []
        self.raw_http_count += 1

        # Branch A: Turning OFF / CLOSE -> release power and wake waiting queue
        if tgt in ("OFF", "CLOSE"):
            freed_w = dev_power if cur_state == "ON" else 0.0
            self.device_states[dev].state = tgt
            self.device_states[dev].last_switch_ts = self.timestamp
            if self.scenario_rules:
                self.manual_rules[dev] = Rule(
                    rule_id=f"R_MAN_{dev.upper()}",
                    target_device=dev,
                    action=tgt,
                    power_w=dev_power,
                    base_priority=0.95,
                    base_weight=12.0,
                    is_boolean_sensor=True,
                    is_safety_critical=False,
                    description=f"手動控制：切換 {dev_label} → {tgt}（釋放 {int(round(freed_w)):,} W）",
                )
            else:
                self.manual_rules.pop(dev, None)
            if cur_state != tgt:
                self.dispatched_http_count += 1
                self._dispatch_to_om2m([DispatchCommand(target_device=dev, action=tgt)])

            # Event-driven re-evaluation of queued rules (manual clicks ignore cooldown lock)
            orig_cool = self.engine.config.cooldown_seconds
            try:
                self.engine.config.cooldown_seconds = 0
                req = CoordinationRequest(
                    timestamp=self.timestamp,
                    power_budget_w=self.power_budget_w,
                    current_device_states=self.device_states,
                    triggered_rules=[],
                )
                result = self.engine.coordinate(
                    req,
                    method=self.mode,
                    use_internal_queue=(self.mode == "proposed"),
                )
            finally:
                self.engine.config.cooldown_seconds = orig_cool

            self.device_states = result.updated_device_states
            if result.actual_dispatched_commands:
                self.dispatched_http_count += len(result.actual_dispatched_commands)
                self._dispatch_to_om2m(result.actual_dispatched_commands)

            g_nodes, g_edges = self._build_manual_graph(
                self.device_states,
                [],
                set(),
                set(),
                set(result.queued_by_resource),
                result.rule_weights,
                result.waiting_queue,
            )
            result.graph_nodes = g_nodes
            result.graph_edges = g_edges
            self.last_result = result

            woken = ", ".join(result.selected_rules)
            if woken:
                msg = f"已手動關閉 {dev_label}（釋放 {int(round(freed_w)):,} W），等待佇列自動喚醒：{woken}。"
            else:
                msg = f"已手動切換 {dev_label} → {tgt}（目前總功率 {int(round(result.total_allocated_power_w)):,} W / {int(round(self.power_budget_w)):,} W）。"
            self.manual_feedback = {"level": "ok", "message": msg}
            return self.snapshot()

        # Branch B: Requesting ON / OPEN -> validate semantic conflicts & power budget
        rule_id = f"R_MAN_{dev.upper()}"
        manual_rule = Rule(
            rule_id=rule_id,
            target_device=dev,
            action=tgt,
            power_w=dev_power,
            base_priority=0.70,
            is_boolean_sensor=True,
            is_safety_critical=False,
            description=f"手動請求：開啟 {dev_label} ({int(round(dev_power if tgt == 'ON' else 0)):,} W)",
        )

        conflicting_active: list[tuple[str, str]] = []
        for other_dev, st in self.device_states.items():
            if other_dev == dev:
                continue
            o_act = st.normalized_state()
            if o_act in ("ON", "OPEN"):
                if conflict_type((dev, tgt), (other_dev, o_act), DEFAULT_SEMANTIC_CONFLICTS) is not None:
                    conflicting_active.append((other_dev, o_act))

        # Check conflicts against active scenario safety-critical rules (e.g. R3, R_SAFE)
        conflicting_safety: list[Rule] = []
        if self.scenario_rules:
            for sr in self.scenario_rules:
                if sr.is_safety_critical:
                    if conflict_type((dev, tgt), (sr.target_device, sr.normalized_action()), DEFAULT_SEMANTIC_CONFLICTS) is not None:
                        conflicting_safety.append(sr)

        if self.mode == "fcfs":
            self.device_states[dev].state = tgt
            self.device_states[dev].last_switch_ts = self.timestamp
            if self.scenario_rules:
                self.manual_rules[dev] = manual_rule
            self.dispatched_http_count += 1
            self._dispatch_to_om2m([DispatchCommand(target_device=dev, action=tgt)])
            active_pwr = self._active_power_from_states(self.device_states)
            is_over = active_pwr > self.power_budget_w + 1e-6
            c_cnt = len(conflicting_active) + len(conflicting_safety)
            g_nodes, g_edges = self._build_manual_graph(
                self.device_states,
                [manual_rule],
                {rule_id},
                set(),
                set(),
                {rule_id: 0.60},
                [],
            )
            self.last_result = CoordinationDetailResult(
                decision_latency_ms=0.05,
                total_allocated_power_w=round(active_pwr, 1),
                selected_rules=[rule_id],
                rejected_by_conflict=[],
                queued_by_resource=[],
                dispatch_commands=[DispatchCommand(target_device=dev, action=tgt)],
                selected_total_weight=0.60,
                rule_weights={rule_id: 0.60},
                updated_device_states=self.device_states,
                actual_dispatched_commands=[DispatchCommand(target_device=dev, action=tgt)],
                raw_command_count=1,
                state_switches=1,
                conflict_count=c_cnt,
                overload=is_over,
                waiting_queue=[],
                graph_nodes=g_nodes,
                graph_edges=g_edges,
                solver_used="fcfs_manual",
            )
            if conflicting_safety:
                snames = "、".join(sr.rule_id for sr in conflicting_safety)
                self.manual_feedback = {
                    "level": "conflict",
                    "message": f"[FCFS 無協調] 已強制執行 {dev_label} {tgt}，違反安全規則 {snames}！",
                }
            elif conflicting_active:
                names = "、".join(f"{DEVICE_ZH_LABELS.get(d, d)} {a}" for d, a in conflicting_active)
                self.manual_feedback = {
                    "level": "conflict",
                    "message": f"[FCFS 無協調] 已強制執行 {dev_label} {tgt}，與運行中的 {names} 發生語意衝突！",
                }
            elif is_over:
                self.manual_feedback = {
                    "level": "overload",
                    "message": f"[FCFS 無協調] 已強制執行 {dev_label} {tgt}，總功率 {int(round(active_pwr)):,} W 超過上限 {int(round(self.power_budget_w)):,} W！",
                }
            else:
                self.manual_feedback = {
                    "level": "ok",
                    "message": f"[FCFS] 已手動切換 {dev_label} → {tgt}（目前總功率 {int(round(active_pwr)):,} W）。",
                }
            return self.snapshot()

        # Coordinated modes (Proposed / Static ILP / Greedy / Static Priority)
        if conflicting_safety:
            snames = "、".join(sr.rule_id for sr in conflicting_safety)
            manual_rule.description = f"手動請求：{dev_label} {tgt}（違反劇本安全規則 {snames}，已攔截）"
            active_pwr = self._active_power_from_states(self.device_states)
            q_views = (
                self.engine.queue_manager.get_views(self.timestamp, self.engine.config)
                if self.mode == "proposed"
                else []
            )
            g_nodes, g_edges = self._build_manual_graph(
                self.device_states,
                [manual_rule],
                set(),
                {rule_id},
                set(),
                {rule_id: 0.60},
                q_views,
            )
            self.last_result = CoordinationDetailResult(
                decision_latency_ms=0.08,
                total_allocated_power_w=round(active_pwr, 1),
                selected_rules=[n["rule_id"] for n in g_nodes if n["status"] == "selected"],
                rejected_by_conflict=[rule_id],
                queued_by_resource=[qv.rule.rule_id for qv in q_views],
                dispatch_commands=[],
                selected_total_weight=self.last_result.selected_total_weight if self.last_result else 0.0,
                rule_weights={**(self.last_result.rule_weights if self.last_result else {}), rule_id: 0.60},
                updated_device_states=self.device_states,
                actual_dispatched_commands=[],
                raw_command_count=1,
                state_switches=0,
                conflict_count=0,
                overload=active_pwr > self.power_budget_w + 1e-6,
                waiting_queue=q_views,
                graph_nodes=g_nodes,
                graph_edges=g_edges,
                solver_used="safety_rule_guard",
            )
            self.manual_feedback = {
                "level": "conflict",
                "message": f"安全規則攔截：目前劇本存在安全保護規則 {snames}，禁止手動執行 {dev_label} {tgt}。",
            }
            return self.snapshot()

        if conflicting_active:
            names = "、".join(f"{DEVICE_ZH_LABELS.get(d, d)} {a}" for d, a in conflicting_active)
            manual_rule.description = f"手動請求：{dev_label} {tgt}（與運行中的 {names} 語意衝突，已攔截）"
            active_pwr = self._active_power_from_states(self.device_states)
            q_views = (
                self.engine.queue_manager.get_views(self.timestamp, self.engine.config)
                if self.mode == "proposed"
                else []
            )
            g_nodes, g_edges = self._build_manual_graph(
                self.device_states,
                [manual_rule],
                set(),
                {rule_id},
                set(),
                {rule_id: 0.60},
                q_views,
            )
            self.last_result = CoordinationDetailResult(
                decision_latency_ms=0.08,
                total_allocated_power_w=round(active_pwr, 1),
                selected_rules=[],
                rejected_by_conflict=[rule_id],
                queued_by_resource=[qv.rule.rule_id for qv in q_views],
                dispatch_commands=[],
                selected_total_weight=0.0,
                rule_weights={rule_id: 0.60},
                updated_device_states=self.device_states,
                actual_dispatched_commands=[],
                raw_command_count=1,
                state_switches=0,
                conflict_count=0,
                overload=active_pwr > self.power_budget_w + 1e-6,
                waiting_queue=q_views,
                graph_nodes=g_nodes,
                graph_edges=g_edges,
                solver_used="conflict_graph_guard",
            )
            self.manual_feedback = {
                "level": "conflict",
                "message": f"語意衝突攔截：無法在 {names} 運行時開啟 {dev_label} {tgt}，請先關閉衝突裝置。",
            }
            return self.snapshot()

        # No semantic conflict -> run shared CoordinationEngine (manual bypasses cooldown lock)
        already_queued_same_action = any(
            qv.rule.target_device == dev and qv.rule.normalized_action() == tgt
            for qv in self.engine.queue_manager.get_views(self.timestamp, self.engine.config)
        )
        orig_cool = self.engine.config.cooldown_seconds
        try:
            self.engine.config.cooldown_seconds = 0
            req = CoordinationRequest(
                timestamp=self.timestamp,
                power_budget_w=self.power_budget_w,
                current_device_states=self.device_states,
                triggered_rules=[manual_rule],
            )
            result = self.engine.coordinate(
                req,
                method=self.mode,
                use_internal_queue=(self.mode == "proposed"),
            )
        finally:
            self.engine.config.cooldown_seconds = orig_cool

        self.device_states = result.updated_device_states
        if rule_id in result.selected_rules:
            if self.scenario_rules:
                self.manual_rules[dev] = manual_rule
            else:
                self.manual_rules.pop(dev, None)
            if result.actual_dispatched_commands:
                self.dispatched_http_count += len(result.actual_dispatched_commands)
                self._dispatch_to_om2m(result.actual_dispatched_commands)
            g_nodes, g_edges = self._build_manual_graph(
                self.device_states,
                [manual_rule],
                {rule_id},
                set(),
                set(result.queued_by_resource),
                result.rule_weights,
                result.waiting_queue,
            )
            result.graph_nodes = g_nodes
            result.graph_edges = g_edges
            self.last_result = result
            self.manual_feedback = {
                "level": "ok",
                "message": f"已核准手動開啟 {dev_label} → {tgt}（總功率 {int(round(result.total_allocated_power_w)):,} W / {int(round(self.power_budget_w)):,} W）。",
            }
        else:
            # Avoid duplicating a device-action already queued by the active scenario
            if already_queued_same_action and self.mode == "proposed":
                self.engine.queue_manager.remove([rule_id])
                result.waiting_queue = self.engine.queue_manager.get_views(
                    self.timestamp, self.engine.config
                )
                result.queued_by_resource = [qv.rule.rule_id for qv in result.waiting_queue]
                manual_rule.description = (
                    f"手動請求：{dev_label} {tgt} ({int(round(dev_power)):,} W，已於佇列等待中)"
                )
            else:
                manual_rule.description = (
                    f"手動請求：{dev_label} {tgt} ({int(round(dev_power)):,} W，超過上限 {int(round(self.power_budget_w)):,} W，排入佇列)"
                )
            q_set = set(result.queued_by_resource) | {rule_id}
            g_nodes, g_edges = self._build_manual_graph(
                self.device_states,
                [manual_rule],
                set(),
                set(),
                q_set,
                result.rule_weights,
                result.waiting_queue,
            )
            result.graph_nodes = g_nodes
            result.graph_edges = g_edges
            self.last_result = result
            projected = int(round(result.total_allocated_power_w + dev_power))
            self.manual_feedback = {
                "level": "queued",
                "message": f"供電上限保護：{dev_label} ({int(round(dev_power)):,} W) 加入後將達 {projected:,} W > {int(round(self.power_budget_w)):,} W，已保留現行裝置並維持於 Waiting Queue。",
            }
        return self.snapshot()

    def recalculate(
        self,
        mode: Optional[str] = None,
        power_budget_w: Optional[float] = None,
        temperature_c: Optional[float] = None,
        mock_om2m: Optional[bool] = None,
    ) -> dict[str, Any]:
        if mode in VALID_MODES:
            self.mode = mode
        if power_budget_w is not None:
            self.power_budget_w = float(power_budget_w)
        if temperature_c is not None:
            self.temperature_c = float(temperature_c)
        if mock_om2m is not None:
            self.mock_om2m = bool(mock_om2m)

        if self.manual_override:
            if self.mode == "fcfs":
                active_pwr = self._active_power_from_states(self.device_states)
                is_over = active_pwr > self.power_budget_w + 1e-6
                if self.last_result is not None:
                    self.last_result.total_allocated_power_w = round(active_pwr, 1)
                    self.last_result.overload = is_over
                self.manual_feedback = (
                    {
                        "level": "overload",
                        "message": f"[FCFS 無協調] 目前負載 {int(round(active_pwr)):,} W 超過上限 {int(round(self.power_budget_w)):,} W！",
                    }
                    if is_over
                    else None
                )
                return self.snapshot()

            orig_cool = self.engine.config.cooldown_seconds
            try:
                self.engine.config.cooldown_seconds = 0
                req = CoordinationRequest(
                    timestamp=self.timestamp,
                    power_budget_w=self.power_budget_w,
                    current_device_states=self.device_states,
                    triggered_rules=[],
                )
                result = self.engine.coordinate(
                    req,
                    method=self.mode,
                    use_internal_queue=(self.mode == "proposed"),
                )
            finally:
                self.engine.config.cooldown_seconds = orig_cool

            self.device_states = result.updated_device_states
            if result.actual_dispatched_commands:
                self.dispatched_http_count += len(result.actual_dispatched_commands)
                self._dispatch_to_om2m(result.actual_dispatched_commands)
            g_nodes, g_edges = self._build_manual_graph(
                self.device_states,
                [],
                set(),
                set(),
                set(result.queued_by_resource),
                result.rule_weights,
                result.waiting_queue,
            )
            result.graph_nodes = g_nodes
            result.graph_edges = g_edges
            self.last_result = result
            return self.snapshot()

        if self.active_scenario in ("1", "2", "3", "4", "5"):
            return self.run_scenario(
                self.active_scenario,
                mode=self.mode,
                power_budget_w=self.power_budget_w,
                temperature_c=self.temperature_c,
                mock_om2m=self.mock_om2m,
            )
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        active_power = sum(
            st.power_w for st in self.device_states.values() if st.normalized_state() == "ON"
        )
        r = self.last_result
        devices_payload = {
            d: {
                "state": st.normalized_state(),
                "power_w": st.power_w,
                "last_switch_ts": st.last_switch_ts,
            }
            for d, st in self.device_states.items()
        }
        queue_payload = [
            {
                "rule_id": qv.rule.rule_id,
                "target_device": qv.rule.target_device,
                "action": qv.rule.normalized_action(),
                "power_w": float(
                    qv.rule.power_w
                    if qv.rule.power_w is not None
                    else DEFAULT_DEVICE_POWERS.get(qv.rule.target_device, 0.0)
                ),
                "description": qv.rule.description,
                "wait_minutes": qv.wait_minutes,
                "urgency": qv.urgency,
                "aging_factor": qv.aging_factor,
                "current_weight": qv.current_weight,
                "base_weight": (
                    qv.rule.base_weight if qv.rule.base_weight is not None else qv.rule.base_priority
                ),
            }
            for qv in (r.waiting_queue if r else self.engine.queue_manager.get_views(self.timestamp, self.engine.config))
        ]
        conflict_rate = 0.0
        if r and r.raw_command_count > 0:
            conflict_rate = round((r.conflict_count / r.raw_command_count) * 100.0, 1)

        return {
            "timestamp": self.timestamp,
            "virtual_elapsed_min": self.virtual_elapsed_min,
            "mode": self.mode,
            "power_budget_w": self.power_budget_w,
            "temperature_c": self.temperature_c,
            "mock_om2m": self.mock_om2m,
            "active_scenario": self.active_scenario,
            "active_power_w": round(r.total_allocated_power_w if r else active_power, 1),
            "overload": bool(r.overload if r else (active_power > self.power_budget_w)),
            "devices": devices_payload,
            "decision_latency_ms": r.decision_latency_ms if r else 0.0,
            "selected_rules": r.selected_rules if r else [],
            "rejected_by_conflict": r.rejected_by_conflict if r else [],
            "queued_by_resource": r.queued_by_resource if r else [],
            "selected_total_weight": r.selected_total_weight if r else 0.0,
            "rule_weights": r.rule_weights if r else {},
            "conflict_count": r.conflict_count if r else 0,
            "conflict_rate_pct": conflict_rate,
            "solver_used": r.solver_used if r else "idle",
            "dispatch_commands": [c.model_dump() for c in (r.dispatch_commands if r else [])],
            "raw_http_count": self.raw_http_count,
            "dispatched_http_count": self.dispatched_http_count,
            "graph_nodes": r.graph_nodes if r else [],
            "graph_edges": r.graph_edges if r else [],
            "waiting_queue": queue_payload,
            "fcfs_trace": r.fcfs_trace if r else [],
            "http_log": self.http_log,
            "method_comparison": self.method_comparison,
            "thrashing_comparison": self.thrashing_comparison,
            "active_scenario_meta": SCENARIO_META.get(self.active_scenario or "", None),
            "manual_feedback": self.manual_feedback,
        }


demo_session = DemoSession()


class DemoParams(BaseModel):
    mode: Optional[str] = None
    power_budget_w: Optional[float] = None
    temperature_c: Optional[float] = None
    mock_om2m: Optional[bool] = None
    minutes: int = 5
    device: str = "AC"
    target_state: Optional[str] = None


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    api_engine.warmup()
    demo_session.engine.warmup()
    yield


app = FastAPI(
    title="oneM2M Resource-Aware Semantic Rule Coordinator Sidecar",
    version="1.0.0",
    lifespan=_lifespan,
)


@app.get("/api/v1/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "semantic-rule-coordinator"}


@app.post("/api/v1/reset")
def reset_api_engine() -> dict[str, str]:
    """Reset the persistent Waiting Queue of the sidecar coordination engine."""
    api_engine.reset()
    return {"status": "reset"}


@app.post("/api/v1/coordinate", response_model=CoordinationResponse)
def coordinate_rules(request: CoordinationRequest) -> CoordinationResponse:
    """Strict REST API contract invoked by Eclipse OM2M CoordinatorClient.java."""
    detail = api_engine.coordinate(request, method="proposed", use_internal_queue=True)
    return detail.to_api_response()


@app.post("/api/v1/om2m/notify")
def om2m_subscription_notify(
    payload: dict[str, Any],
    dry_run: bool = False,
) -> dict[str, Any]:
    """Receive oneM2M m2m:sgn notifications (handles vrq handshake and sensor updates)."""
    return om2m_bridge.handle_notification(payload, dry_run=dry_run)


@app.get("/api/v1/om2m/status")
def get_om2m_status(probe: bool = True) -> dict[str, Any]:
    """Return current OM2M configuration, optional live connectivity probe, and bridge state."""
    return {
        "config": om2m_config.model_dump(),
        "connectivity": probe_om2m(om2m_config) if probe else None,
        "sensor_values": dict(om2m_bridge.sensor_values),
        "device_states": {k: v.model_dump() for k, v in om2m_bridge.device_states.items()},
        "last_notification": om2m_bridge.last_notification,
        "recent_dispatches": om2m_bridge.recent_dispatches[:15],
    }


@app.post("/api/v1/om2m/config")
def update_om2m_config(update: OM2MConfigUpdate) -> dict[str, Any]:
    """Dynamically update Eclipse OM2M connection settings without restarting the sidecar."""
    om2m_config.apply_update(update)
    return {"status": "updated", "config": om2m_config.model_dump()}


@app.post("/api/v1/om2m/sync_states")
def sync_om2m_states() -> dict[str, Any]:
    """Sync live actuator states from the configured OM2M CSE (/la endpoints)."""
    return om2m_bridge.sync_device_states_from_cse()


@app.get("/api/v1/demo/state")
def get_demo_state() -> dict[str, Any]:
    return demo_session.snapshot()


@app.post("/api/v1/demo/reset")
def reset_demo() -> dict[str, Any]:
    return demo_session.reset(keep_settings=True)


@app.post("/api/v1/demo/scenario/{scenario_id}")
def run_demo_scenario(scenario_id: str, params: Optional[DemoParams] = None) -> dict[str, Any]:
    p = params or DemoParams()
    return demo_session.run_scenario(
        scenario_id,
        mode=p.mode,
        power_budget_w=p.power_budget_w,
        temperature_c=p.temperature_c,
        mock_om2m=p.mock_om2m,
    )


@app.post("/api/v1/demo/fast_forward")
def fast_forward_demo(params: Optional[DemoParams] = None) -> dict[str, Any]:
    p = params or DemoParams()
    return demo_session.fast_forward(minutes=p.minutes)


@app.post("/api/v1/demo/release_ac")
def release_ac_demo(params: Optional[DemoParams] = None) -> dict[str, Any]:
    p = params or DemoParams()
    return demo_session.release_device(device=p.device or "AC")


@app.post("/api/v1/demo/toggle_device")
def toggle_device_demo(params: Optional[DemoParams] = None) -> dict[str, Any]:
    p = params or DemoParams()
    return demo_session.toggle_device(device=p.device, target_state=p.target_state)


@app.post("/api/v1/demo/recalculate")
def recalculate_demo(params: Optional[DemoParams] = None) -> dict[str, Any]:
    p = params or DemoParams()
    return demo_session.recalculate(
        mode=p.mode,
        power_budget_w=p.power_budget_w,
        temperature_c=p.temperature_c,
        mock_om2m=p.mock_om2m,
    )


@app.get("/api/v1/demo/benchmark")
def get_benchmark_summary() -> dict[str, Any]:
    summary_path = BENCHMARK_RESULTS_DIR / "benchmark_summary.json"
    if not summary_path.exists():
        return {"available": False, "message": "Run `python -m simulator.runner` to generate benchmark results."}
    with summary_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    data["available"] = True
    return data


if BENCHMARK_FIGURES_DIR.exists():
    app.mount("/figures", StaticFiles(directory=str(BENCHMARK_FIGURES_DIR)), name="figures")


@app.get("/figures/{filename}")
def serve_figure(filename: str) -> FileResponse:
    target = (BENCHMARK_FIGURES_DIR / filename).resolve()
    if not str(target).startswith(str(BENCHMARK_FIGURES_DIR.resolve())) or not target.exists():
        raise HTTPException(status_code=404, detail="Figure not found")
    return FileResponse(str(target))


@app.get("/ui/figures/{filename}")
def serve_ui_figure(filename: str) -> FileResponse:
    return serve_figure(filename)


@app.get("/ui/data/{filename}")
def serve_ui_data(filename: str) -> FileResponse:
    target = (BENCHMARK_RESULTS_DIR / filename).resolve()
    if not str(target).startswith(str(BENCHMARK_RESULTS_DIR.resolve())) or not target.exists():
        raise HTTPException(status_code=404, detail="Data file not found")
    return FileResponse(str(target))


@app.get("/ui/presenter")
@app.get("/ui/presenter.html")
def serve_presenter() -> FileResponse:
    presenter_file = DASHBOARD_STATIC_DIR / "presenter.html"
    if not presenter_file.exists():
        raise HTTPException(status_code=404, detail="Presenter View not built yet")
    return FileResponse(str(presenter_file))


if DASHBOARD_STATIC_DIR.exists():
    app.mount("/ui/static", StaticFiles(directory=str(DASHBOARD_STATIC_DIR)), name="dashboard_static")
    app.mount("/ui", StaticFiles(directory=str(DASHBOARD_STATIC_DIR), html=True), name="dashboard_root")


@app.get("/ui")
def redirect_ui_slash() -> RedirectResponse:
    return RedirectResponse(url="/ui/")


@app.get("/")
def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/ui/")
