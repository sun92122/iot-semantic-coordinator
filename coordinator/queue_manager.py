"""Waiting queue manager, dispatch deduplicator, and stateful CoordinationEngine."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from coordinator.conflict_graph import (
    DEFAULT_SEMANTIC_CONFLICTS,
    SemanticConflictSet,
    aggregate_device_actions,
    build_conflict_graph,
    export_rule_conflict_graph,
    resolve_device_power,
)
from coordinator.models import (
    DEFAULT_CONFIG,
    CoordinationConfig,
    CoordinationDetailResult,
    CoordinationRequest,
    DeviceState,
    DispatchCommand,
    QueuedRuleView,
    Rule,
)
from coordinator.solver import (
    solve_fcfs,
    solve_greedy_ratio_cg,
    solve_kcg_ilp,
    solve_static_priority_cg,
    warmup_solver,
)
from coordinator.weight_engine import compute_aging, compute_rule_weight, compute_urgency


@dataclass
class _QueuedRecord:
    rule: Rule
    enter_ts: int
    last_updated_ts: int


class WaitingQueueManager:
    """Tracks rules deferred due to power/resource limits, aging, and expiration."""

    def __init__(self) -> None:
        self._entries: dict[str, _QueuedRecord] = {}

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)

    def contains(self, rule_id: str) -> bool:
        return rule_id in self._entries

    def enqueue(self, rules: Iterable[Rule], timestamp: int) -> None:
        for r in rules:
            if r.rule_id in self._entries:
                rec = self._entries[r.rule_id]
                rec.rule = r.model_copy(deep=True)
                rec.last_updated_ts = timestamp
            else:
                self._entries[r.rule_id] = _QueuedRecord(
                    rule=r.model_copy(deep=True),
                    enter_ts=timestamp,
                    last_updated_ts=timestamp,
                )

    def remove(self, rule_ids: Iterable[str]) -> None:
        for rid in rule_ids:
            self._entries.pop(rid, None)

    def prune_expired(
        self,
        timestamp: int,
        predicate: Optional[Callable[[Rule], bool]] = None,
    ) -> list[str]:
        """Remove queued rules whose conditions no longer hold or whose TTL elapsed."""
        removed: list[str] = []
        for rid, rec in list(self._entries.items()):
            r = rec.rule
            expired = (
                (not r.condition_active)
                or (r.valid_until_ts is not None and timestamp > r.valid_until_ts)
                or (predicate is not None and not predicate(r))
            )
            if expired:
                removed.append(rid)
                del self._entries[rid]
        return removed

    def get_wait_minutes(self, rule_id: str, timestamp: int) -> float:
        rec = self._entries.get(rule_id)
        if rec is None:
            return 0.0
        return max(0.0, (timestamp - rec.enter_ts) / 60.0)

    def get_active_rules(self, timestamp: int) -> list[tuple[Rule, float]]:
        return [
            (rec.rule.model_copy(deep=True), max(0.0, (timestamp - rec.enter_ts) / 60.0))
            for rec in self._entries.values()
        ]

    def get_views(
        self,
        timestamp: int,
        config: CoordinationConfig = DEFAULT_CONFIG,
    ) -> list[QueuedRuleView]:
        views: list[QueuedRuleView] = []
        for rec in self._entries.values():
            wait_min = max(0.0, (timestamp - rec.enter_ts) / 60.0)
            u = compute_urgency(rec.rule)
            f = compute_aging(wait_min, config.kappa)
            w = compute_rule_weight(rec.rule, wait_minutes=wait_min, config=config)
            views.append(
                QueuedRuleView(
                    rule=rec.rule.model_copy(deep=True),
                    enter_ts=rec.enter_ts,
                    wait_minutes=round(wait_min, 2),
                    urgency=round(u, 4),
                    aging_factor=round(f, 4),
                    current_weight=round(w, 4),
                )
            )
        views.sort(key=lambda v: (-v.current_weight, v.enter_ts, v.rule.rule_id))
        return views


class ActionDispatcherPy:
    """Python mirror of ActionDispatcher.java: deduplicates & suppresses no-op commands."""

    @staticmethod
    def dispatch(
        commands: list[DispatchCommand],
        current_device_states: dict[str, DeviceState],
        rules: list[Rule],
        timestamp: int,
        allow_duplicates: bool = False,
    ) -> tuple[list[DispatchCommand], dict[str, DeviceState], int]:
        updated = {k: v.model_copy(deep=True) for k, v in current_device_states.items()}
        actual_http: list[DispatchCommand] = []
        switches = 0

        if allow_duplicates:
            for cmd in commands:
                dev = cmd.target_device
                act = cmd.action.strip().upper()
                prev = updated.get(
                    dev,
                    DeviceState(state="OFF", power_w=resolve_device_power(dev, rules, updated)),
                )
                actual_http.append(DispatchCommand(target_device=dev, action=act))
                if prev.normalized_state() != act:
                    switches += 1
                    prev.state = act
                    prev.last_switch_ts = timestamp
                updated[dev] = prev
            return actual_http, updated, switches

        # Deduplicate per device (last wins if ever repeated) and suppress no-ops
        dedup: dict[str, str] = {}
        order: list[str] = []
        for cmd in commands:
            dev = cmd.target_device
            act = cmd.action.strip().upper()
            if dev not in dedup:
                order.append(dev)
            dedup[dev] = act

        for dev in order:
            act = dedup[dev]
            prev = updated.get(
                dev,
                DeviceState(state="OFF", power_w=resolve_device_power(dev, rules, updated)),
            )
            if prev.normalized_state() != act:
                actual_http.append(DispatchCommand(target_device=dev, action=act))
                switches += 1
                prev.state = act
                prev.last_switch_ts = timestamp
            updated[dev] = prev

        return actual_http, updated, switches


class CoordinationEngine:
    """Single Source of Truth decision engine used by API, simulator, and dashboard."""

    def __init__(
        self,
        config: Optional[CoordinationConfig] = None,
        semantic_conflicts: Optional[SemanticConflictSet] = None,
        auto_warmup: bool = True,
    ) -> None:
        self.config = config.model_copy(deep=True) if config else DEFAULT_CONFIG.model_copy(deep=True)
        self.semantic_conflicts = (
            DEFAULT_SEMANTIC_CONFLICTS if semantic_conflicts is None else semantic_conflicts
        )
        self.queue_manager = WaitingQueueManager()
        self._last_timestamp: Optional[int] = None
        if auto_warmup:
            warmup_solver()

    def reset(self) -> None:
        self.queue_manager.clear()
        self._last_timestamp = None

    def warmup(self) -> None:
        warmup_solver()

    def coordinate(
        self,
        request: CoordinationRequest,
        method: str = "proposed",
        use_internal_queue: bool = True,
        external_wait_minutes: Optional[dict[str, float]] = None,
        prune_predicate: Optional[Callable[[Rule], bool]] = None,
    ) -> CoordinationDetailResult:
        """Run one coordination cycle using the exact shared decision pipeline.

        method values:
          - "proposed": KCG-ILP + power tie-break + adaptive W(t) + queue + switching penalty
          - "static_ilp": Static-Weight KCG-ILP (no adaptive weights, no queue)
          - "greedy_ratio": Greedy (W/p) + conflict graph
          - "static_priority": Static Priority + conflict graph
          - "fcfs": Original Lab 7 FCFS (no conflict resolution, no power cap)
        """
        t0 = time.perf_counter()
        ts = request.timestamp
        budget = float(request.power_budget_w)
        states = {k: v.model_copy(deep=True) for k, v in request.current_device_states.items()}

        # Ensure every device referenced by incoming rules has a state entry
        for r in request.triggered_rules:
            if r.target_device not in states:
                states[r.target_device] = DeviceState(
                    state="OFF",
                    power_w=resolve_device_power(r.target_device, request.triggered_rules, states),
                    last_switch_ts=0,
                )
            elif states[r.target_device].power_w <= 0 and r.power_w:
                states[r.target_device].power_w = float(r.power_w)

        # Merge triggered rules with still-valid queued rules for Proposed Method
        merged_rules_map: dict[str, Rule] = {}
        wait_minutes_map: dict[str, float] = {}

        if method == "proposed" and use_internal_queue:
            if self._last_timestamp is not None and ts < self._last_timestamp:
                self.queue_manager.clear()
            self._last_timestamp = ts
            self.queue_manager.prune_expired(ts, predicate=prune_predicate)
            for qr, wmin in self.queue_manager.get_active_rules(ts):
                merged_rules_map[qr.rule_id] = qr
                wait_minutes_map[qr.rule_id] = wmin

        for r in request.triggered_rules:
            if r.rule_id in merged_rules_map:
                # Refresh sensor values while preserving original queue enter_ts
                merged_rules_map[r.rule_id] = r.model_copy(deep=True)
            else:
                merged_rules_map[r.rule_id] = r.model_copy(deep=True)
                wait_minutes_map[r.rule_id] = (
                    external_wait_minutes.get(r.rule_id, 0.0) if external_wait_minutes else 0.0
                )

        if external_wait_minutes:
            for rid, wmin in external_wait_minutes.items():
                if rid in merged_rules_map:
                    wait_minutes_map[rid] = max(wait_minutes_map.get(rid, 0.0), wmin)

        all_rules = list(merged_rules_map.values())
        static_only = method in ("static_priority", "greedy_ratio", "static_ilp")

        rule_weights: dict[str, float] = {
            r.rule_id: compute_rule_weight(
                r,
                wait_minutes=0.0 if static_only else wait_minutes_map.get(r.rule_id, 0.0),
                config=self.config,
                static_only=static_only,
            )
            for r in all_rules
        }

        if method == "fcfs":
            sol = solve_fcfs(all_rules, states, budget, self.semantic_conflicts)
            actual_cmds, updated_states, switches = ActionDispatcherPy.dispatch(
                sol.dispatch_commands, states, all_rules, ts, allow_duplicates=True
            )
        else:
            nodes = aggregate_device_actions(all_rules, rule_weights, states, self.config)
            graph = build_conflict_graph(nodes, self.semantic_conflicts)

            if method == "static_priority":
                sol = solve_static_priority_cg(
                    all_rules, nodes, graph, budget, states, ts, self.config, self.semantic_conflicts
                )
            elif method == "greedy_ratio":
                sol = solve_greedy_ratio_cg(
                    all_rules, nodes, graph, budget, states, ts, self.config, self.semantic_conflicts
                )
            elif method == "static_ilp":
                sol = solve_kcg_ilp(
                    all_rules,
                    nodes,
                    graph,
                    budget,
                    states,
                    ts,
                    self.config,
                    self.semantic_conflicts,
                    enable_tie_break=False,
                    enable_switching_penalty=False,
                    enable_cooldown=False,
                )
            elif method == "proposed":
                sol = solve_kcg_ilp(
                    all_rules,
                    nodes,
                    graph,
                    budget,
                    states,
                    ts,
                    self.config,
                    self.semantic_conflicts,
                    enable_tie_break=True,
                    enable_switching_penalty=True,
                    enable_cooldown=True,
                )
            else:
                raise ValueError(f"Unknown coordination method: {method}")

            actual_cmds, updated_states, switches = ActionDispatcherPy.dispatch(
                sol.dispatch_commands, states, all_rules, ts, allow_duplicates=False
            )

            if method == "proposed" and use_internal_queue:
                self.queue_manager.remove(sol.selected_rules)
                self.queue_manager.remove(sol.rejected_by_conflict)
                queued_objs = [merged_rules_map[rid] for rid in sol.queued_by_resource]
                self.queue_manager.enqueue(queued_objs, ts)

        latency_ms = (time.perf_counter() - t0) * 1000.0

        sel_set = set(sol.selected_rules)
        rej_set = set(sol.rejected_by_conflict)
        que_set = set(sol.queued_by_resource)

        selected_total_weight = round(sum(rule_weights.get(rid, 0.0) for rid in sol.selected_rules), 4)
        if method == "fcfs":
            selected_agg_weight = selected_total_weight
        else:
            selected_agg_weight = round(
                sum(
                    n.aggregated_weight
                    for n in aggregate_device_actions(all_rules, rule_weights, states, self.config)
                    if n.node_id in sol.selected_node_ids
                ),
                4,
            )

        g_nodes, g_edges = export_rule_conflict_graph(
            all_rules, rule_weights, sel_set, rej_set, que_set, self.semantic_conflicts
        )
        queue_views = (
            self.queue_manager.get_views(ts, self.config)
            if (method == "proposed" and use_internal_queue)
            else []
        )

        return CoordinationDetailResult(
            decision_latency_ms=round(latency_ms, 3),
            total_allocated_power_w=sol.total_allocated_power_w,
            selected_rules=sol.selected_rules,
            rejected_by_conflict=sol.rejected_by_conflict,
            queued_by_resource=sol.queued_by_resource,
            dispatch_commands=sol.dispatch_commands,
            selected_total_weight=selected_total_weight,
            selected_aggregated_weight=selected_agg_weight,
            rule_weights={k: round(v, 4) for k, v in rule_weights.items()},
            updated_device_states=updated_states,
            actual_dispatched_commands=actual_cmds,
            raw_command_count=len(all_rules),
            state_switches=switches,
            conflict_count=sol.conflict_count,
            overload=sol.overload,
            waiting_queue=queue_views,
            graph_nodes=g_nodes,
            graph_edges=g_edges,
            solver_used=sol.solver_used,
            fcfs_trace=sol.fcfs_trace,
        )
