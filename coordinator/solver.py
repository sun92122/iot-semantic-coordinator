"""KCG-ILP solver (OR-Tools / PuLP), baselines 1-4, and Greedy+Local Search fallback."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import networkx as nx

from coordinator.conflict_graph import (
    DEFAULT_SEMANTIC_CONFLICTS,
    SemanticConflictSet,
    conflict_type,
    resolve_device_power,
)
from coordinator.models import (
    DEFAULT_CONFIG,
    CandidateNode,
    CoordinationConfig,
    DeviceState,
    DispatchCommand,
    Rule,
)

try:
    from ortools.linear_solver import pywraplp

    _ORTOOLS_AVAILABLE = True
except ImportError:  # pragma: no cover
    pywraplp = None
    _ORTOOLS_AVAILABLE = False

try:
    import pulp

    _PULP_AVAILABLE = True
except ImportError:  # pragma: no cover
    pulp = None
    _PULP_AVAILABLE = False


@dataclass
class SolverOutput:
    selected_node_ids: set[str]
    selected_rules: list[str]
    rejected_by_conflict: list[str]
    queued_by_resource: list[str]
    dispatch_commands: list[DispatchCommand]
    kept_on_devices: set[str]
    total_allocated_power_w: float
    conflict_count: int = 0
    overload: bool = False
    solver_used: str = "ortools_cbc"
    fcfs_trace: list[dict] = field(default_factory=list)


def _device_on_cooldown(
    device: str,
    device_states: dict[str, DeviceState],
    timestamp: int,
    cooldown_seconds: int,
) -> bool:
    if cooldown_seconds <= 0 or device not in device_states:
        return False
    last_ts = device_states[device].last_switch_ts
    if last_ts <= 0:
        return False
    return (timestamp - last_ts) < cooldown_seconds


def _collect_keep_on_devices(
    nodes: list[CandidateNode],
    device_states: dict[str, DeviceState],
    rules: list[Rule],
) -> tuple[dict[str, float], dict[str, CandidateNode], dict[str, CandidateNode]]:
    """Identify currently-ON devices that must be tracked for stateful power accounting."""
    on_node_by_dev: dict[str, CandidateNode] = {}
    off_node_by_dev: dict[str, CandidateNode] = {}
    for n in nodes:
        if n.action == "ON":
            on_node_by_dev[n.target_device] = n
        elif n.action == "OFF":
            off_node_by_dev[n.target_device] = n

    keep_on_power: dict[str, float] = {}
    for dev, st in device_states.items():
        if st.normalized_state() == "ON":
            p = resolve_device_power(dev, rules, device_states)
            if p > 0:
                keep_on_power[dev] = p
    return keep_on_power, on_node_by_dev, off_node_by_dev


def _classify_unselected(
    rules: list[Rule],
    nodes: list[CandidateNode],
    graph: nx.Graph,
    selected_node_ids: set[str],
    kept_on_devices: set[str],
    locked_cooldown_node_ids: set[str],
    semantic_conflicts: SemanticConflictSet,
) -> tuple[list[str], list[str], list[str]]:
    """Classify input rules (preserving input order) into selected, conflict, and queued."""
    selected_rule_set: set[str] = set()
    conflict_rule_set: set[str] = set()
    queued_rule_set: set[str] = set()

    selected_nodes = [n for n in nodes if n.node_id in selected_node_ids]
    node_by_id = {n.node_id: n for n in nodes}

    for n in nodes:
        if n.node_id in selected_node_ids:
            selected_rule_set.update(n.rule_ids)
            continue

        # Check conflict against any selected candidate node
        has_conflict = any(graph.has_edge(n.node_id, s_id) for s_id in selected_node_ids)
        # Check semantic/direct conflict against any retained ON device
        if not has_conflict:
            n_key = (n.target_device, n.action)
            for dev in kept_on_devices:
                if conflict_type(n_key, (dev, "ON"), semantic_conflicts) is not None:
                    has_conflict = True
                    break

        if has_conflict and n.node_id not in locked_cooldown_node_ids:
            conflict_rule_set.update(n.rule_ids)
        elif has_conflict and n.is_safety_critical:
            conflict_rule_set.update(n.rule_ids)
        else:
            # If node consumes 0 W and wasn't cooldown-locked, check if it lost conflict
            if n.power_w == 0.0 and n.node_id not in locked_cooldown_node_ids:
                higher_conflict = any(
                    node_by_id[nbr].solver_weight >= n.solver_weight
                    for nbr in graph.neighbors(n.node_id)
                )
                if higher_conflict:
                    conflict_rule_set.update(n.rule_ids)
                    continue
            queued_rule_set.update(n.rule_ids)

    selected_rules = [r.rule_id for r in rules if r.rule_id in selected_rule_set]
    rejected_by_conflict = [r.rule_id for r in rules if r.rule_id in conflict_rule_set]
    queued_by_resource = [r.rule_id for r in rules if r.rule_id in queued_rule_set]
    return selected_rules, rejected_by_conflict, queued_by_resource


def _build_dispatch_commands(
    rules: list[Rule],
    nodes: list[CandidateNode],
    selected_node_ids: set[str],
    initially_on_devices: set[str],
    kept_on_devices: set[str],
) -> list[DispatchCommand]:
    """Emit deduplicated commands for selected nodes plus any load-shed OFF actions."""
    seen: set[str] = set()
    cmds: list[DispatchCommand] = []
    node_by_rule: dict[str, CandidateNode] = {}
    for n in nodes:
        for rid in n.rule_ids:
            node_by_rule[rid] = n

    for r in rules:
        n = node_by_rule.get(r.rule_id)
        if n is None or n.node_id not in selected_node_ids:
            continue
        if n.target_device not in seen:
            seen.add(n.target_device)
            cmds.append(DispatchCommand(target_device=n.target_device, action=n.action))

    # Any device that was ON and neither kept ON nor explicitly targeted by a selected rule
    # must be turned OFF to respect the power budget / semantic constraint.
    for dev in sorted(initially_on_devices):
        if dev not in kept_on_devices and dev not in seen:
            seen.add(dev)
            cmds.append(DispatchCommand(target_device=dev, action="OFF"))
    return cmds


def _compute_total_active_power(
    nodes: list[CandidateNode],
    selected_node_ids: set[str],
    kept_on_devices: set[str],
    keep_on_power: dict[str, float],
) -> float:
    active_on_power: dict[str, float] = {}
    for dev in kept_on_devices:
        active_on_power[dev] = keep_on_power.get(dev, 0.0)
    for n in nodes:
        if n.node_id in selected_node_ids:
            if n.action == "ON":
                active_on_power[n.target_device] = n.power_w
            elif n.action == "OFF":
                active_on_power.pop(n.target_device, None)
    return float(sum(active_on_power.values()))


def _retention_weights(
    nodes: list[CandidateNode],
    keep_on_power: dict[str, float],
    off_node_by_dev: dict[str, CandidateNode],
    power_budget_w: float,
    sem: SemanticConflictSet,
) -> dict[str, float]:
    """Assign retention value to currently-ON devices without triggered OFF rules.

    Ensures running appliances (e.g. AC during +5 min queue aging) are not preempted
    before they finish, while:
      - Never blocking an explicit OFF rule targeting the same device.
      - Never blocking a safety-critical rule (direct or semantic conflict).
      - Gracefully shedding lowest-priority devices if power_budget_w drops below active load.
    """
    max_non_safe = max(
        (n.solver_weight for n in nodes if not n.is_safety_critical),
        default=1.0,
    )
    base_retain = max_non_safe + 15.0
    total_uncontested_on = sum(
        p for dev, p in keep_on_power.items() if dev not in off_node_by_dev
    )
    weights: dict[str, float] = {}
    # For currently-ON devices that have an active ON rule AND are NOT in keep_var,
    # their ON decision is controlled by y[dev:ON] directly. Wait: in Proposed mode,
    # if a device is ON with an active rule of weight W and a competing rule has higher W,
    # y[dev:ON] will naturally yield (turning the device OFF to save budget).
    for dev, p in keep_on_power.items():
        if dev in off_node_by_dev:
            # An explicit OFF rule targets this device: let rule weights decide directly.
            weights[dev] = 0.0
            continue
        has_safety_conflict = any(
            n.is_safety_critical
            and conflict_type((dev, "ON"), (n.target_device, n.action), sem) is not None
            for n in nodes
        )
        if has_safety_conflict:
            weights[dev] = 0.0
        elif total_uncontested_on <= power_budget_w:
            weights[dev] = base_retain
        else:
            # Emergency shed mode (budget dropped below currently active load)
            weights[dev] = base_retain - (p * 1e-4)
    return weights


def _solve_greedy_internal(
    rules: list[Rule],
    nodes: list[CandidateNode],
    graph: nx.Graph,
    power_budget_w: float,
    device_states: dict[str, DeviceState],
    timestamp: int,
    config: CoordinationConfig,
    sort_mode: str = "weight",  # "weight" | "ratio" | "local_search"
    semantic_conflicts: Optional[SemanticConflictSet] = None,
    use_cooldown: bool = True,
) -> SolverOutput:
    sem = DEFAULT_SEMANTIC_CONFLICTS if semantic_conflicts is None else semantic_conflicts
    keep_on_power, on_node_by_dev, off_node_by_dev = _collect_keep_on_devices(
        nodes, device_states, rules
    )

    locked_cooldown: set[str] = set()
    if use_cooldown and config.cooldown_seconds > 0:
        for n in nodes:
            if (
                n.causes_switch == 1
                and not n.is_safety_critical
                and _device_on_cooldown(n.target_device, device_states, timestamp, config.cooldown_seconds)
            ):
                locked_cooldown.add(n.node_id)

    # First reserve currently-ON devices that don't have a conflicting safety OFF rule
    kept_on_devices: set[str] = set()
    selected_node_ids: set[str] = set()
    used_power = 0.0

    # Pre-select safety-critical nodes first in priority order
    safety_nodes = sorted(
        [n for n in nodes if n.is_safety_critical],
        key=lambda n: (-n.solver_weight, n.power_w, n.node_id),
    )
    for n in safety_nodes:
        if any(graph.has_edge(n.node_id, s) for s in selected_node_ids):
            continue
        if used_power + n.power_w <= power_budget_w + 1e-9:
            selected_node_ids.add(n.node_id)
            used_power += n.power_w

    # Retain currently-ON devices ONLY when no explicit ON or OFF rule targets them
    # (matching keep_var in KCG-ILP) and they don't conflict with selected safety rules.
    for dev in sorted(keep_on_power.keys()):
        if dev in off_node_by_dev or dev in on_node_by_dev:
            continue
        if any(
            conflict_type((dev, "ON"), (n.target_device, n.action), sem) is not None
            for n in nodes
            if n.node_id in selected_node_ids
        ):
            continue
        p = keep_on_power[dev]
        if used_power + p <= power_budget_w + 1e-9:
            kept_on_devices.add(dev)
            used_power += p

    # Now consider remaining non-safety candidate nodes
    remaining = [
        n
        for n in nodes
        if n.node_id not in selected_node_ids
        and n.node_id not in locked_cooldown
        and not n.is_safety_critical
    ]
    if sort_mode == "ratio":
        remaining.sort(
            key=lambda n: (
                0 if n.power_w == 0 else 1,
                -(n.solver_weight / n.power_w) if n.power_w > 0 else -n.solver_weight,
                n.power_w,
                n.node_id,
            )
        )
    else:
        remaining.sort(key=lambda n: (-n.solver_weight, n.power_w, n.node_id))

    for n in remaining:
        if any(graph.has_edge(n.node_id, s) for s in selected_node_ids):
            continue
        if any(
            conflict_type((n.target_device, n.action), (dev, "ON"), sem) is not None
            for dev in kept_on_devices
            if dev != n.target_device
        ):
            continue
        if n.action == "OFF" and n.target_device in kept_on_devices:
            # Don't turn off an already-retained device unless we freed it above
            continue
        # Avoid double-counting power for a device already in kept_on_devices
        incremental_power = (
            0.0 if (n.action == "ON" and n.target_device in kept_on_devices) else n.power_w
        )
        if used_power + incremental_power <= power_budget_w + 1e-9:
            selected_node_ids.add(n.node_id)
            used_power += incremental_power
            if n.action == "ON" and n.target_device in keep_on_power:
                kept_on_devices.add(n.target_device)

    # Optional 1-swap / 1-for-2 local search improvement for fallback solver
    if sort_mode == "local_search" and len(remaining) <= 250:
        eps = config.power_tie_break_eps
        lam = config.switching_penalty_lambda

        def _obj(s_ids: set[str]) -> float:
            return sum(
                n.solver_weight - eps * n.power_w - lam * n.causes_switch
                for n in nodes
                if n.node_id in s_ids
            )

        best_obj = _obj(selected_node_ids)
        unselected_pool = [n for n in remaining if n.node_id not in selected_node_ids]
        for cand in unselected_pool[:60]:
            conflicts = [
                n
                for n in nodes
                if n.node_id in selected_node_ids
                and not n.is_safety_critical
                and (graph.has_edge(cand.node_id, n.node_id))
            ]
            if len(conflicts) > 1:
                continue
            trial = set(selected_node_ids)
            for c in conflicts:
                trial.discard(c.node_id)
            trial.add(cand.node_id)
            trial_power = _compute_total_active_power(
                nodes, trial, kept_on_devices - {c.target_device for c in conflicts}, keep_on_power
            )
            if trial_power <= power_budget_w + 1e-9 and _obj(trial) > best_obj + 1e-9:
                selected_node_ids = trial
                best_obj = _obj(trial)

    # If a currently-ON device was cooldown-locked on OFF and still fits within budget, keep it ON
    for dev in keep_on_power:
        off_node = off_node_by_dev.get(dev)
        if off_node is not None and off_node.node_id in locked_cooldown:
            trial_kept = set(kept_on_devices)
            trial_kept.add(dev)
            if _compute_total_active_power(nodes, selected_node_ids, trial_kept, keep_on_power) <= power_budget_w + 1e-9:
                kept_on_devices.add(dev)

    total_power = _compute_total_active_power(nodes, selected_node_ids, kept_on_devices, keep_on_power)
    sel_rules, rej_conflict, queued_res = _classify_unselected(
        rules, nodes, graph, selected_node_ids, kept_on_devices, locked_cooldown, sem
    )
    cmds = _build_dispatch_commands(
        rules, nodes, selected_node_ids, set(keep_on_power.keys()), kept_on_devices
    )
    label = {
        "weight": "static_priority_cg",
        "ratio": "greedy_ratio_cg",
        "local_search": "greedy_local_search_fallback",
    }.get(sort_mode, "greedy")

    return SolverOutput(
        selected_node_ids=selected_node_ids,
        selected_rules=sel_rules,
        rejected_by_conflict=rej_conflict,
        queued_by_resource=queued_res,
        dispatch_commands=cmds,
        kept_on_devices=kept_on_devices,
        total_allocated_power_w=round(total_power, 4),
        conflict_count=0,
        overload=total_power > power_budget_w + 1e-6,
        solver_used=label,
    )


def solve_fcfs(
    rules: list[Rule],
    device_states: dict[str, DeviceState],
    power_budget_w: float,
    semantic_conflicts: Optional[SemanticConflictSet] = None,
) -> SolverOutput:
    """Baseline 1: Original Lab 7 FCFS (no conflict graph, no power cap, no dedup)."""
    sem = DEFAULT_SEMANTIC_CONFLICTS if semantic_conflicts is None else semantic_conflicts
    cmds: list[DispatchCommand] = []
    seen_actions_per_dev: dict[str, set[str]] = {}
    selected_action_pairs: list[tuple[str, str]] = []
    sim_on: dict[str, float] = {
        dev: resolve_device_power(dev, rules, device_states)
        for dev, st in device_states.items()
        if st.normalized_state() == "ON"
    }
    trace: list[dict] = []
    conflict_count = 0

    for r in rules:
        act = r.normalized_action()
        dev = r.target_device
        dev_power = resolve_device_power(dev, rules, device_states)
        cmds.append(DispatchCommand(target_device=dev, action=act))

        prev_actions = seen_actions_per_dev.setdefault(dev, set())
        rule_conflict = False
        if any(a != act for a in prev_actions):
            conflict_count += 1
            rule_conflict = True
        else:
            for p_dev, p_act in selected_action_pairs:
                if conflict_type((dev, act), (p_dev, p_act), sem) is not None:
                    conflict_count += 1
                    rule_conflict = True
                    break

        prev_actions.add(act)
        selected_action_pairs.append((dev, act))
        if act == "ON":
            sim_on[dev] = dev_power
        elif act == "OFF":
            sim_on.pop(dev, None)

        trace.append(
            {
                "rule_id": r.rule_id,
                "target_device": dev,
                "action": act,
                "running_power_w": round(sum(sim_on.values()), 2),
                "conflict": rule_conflict,
            }
        )

    total_power = float(sum(sim_on.values()))
    return SolverOutput(
        selected_node_ids={f"{r.target_device}:{r.normalized_action()}" for r in rules},
        selected_rules=[r.rule_id for r in rules],
        rejected_by_conflict=[],
        queued_by_resource=[],
        dispatch_commands=cmds,
        kept_on_devices=set(sim_on.keys()),
        total_allocated_power_w=round(total_power, 4),
        conflict_count=conflict_count,
        overload=total_power > power_budget_w + 1e-6,
        solver_used="fcfs_no_coordination",
        fcfs_trace=trace,
    )


def solve_static_priority_cg(
    rules: list[Rule],
    nodes: list[CandidateNode],
    graph: nx.Graph,
    power_budget_w: float,
    device_states: dict[str, DeviceState],
    timestamp: int,
    config: CoordinationConfig = DEFAULT_CONFIG,
    semantic_conflicts: Optional[SemanticConflictSet] = None,
) -> SolverOutput:
    """Baseline 2: Conflict graph + greedy truncation by static priority."""
    return _solve_greedy_internal(
        rules,
        nodes,
        graph,
        power_budget_w,
        device_states,
        timestamp,
        config,
        sort_mode="weight",
        semantic_conflicts=semantic_conflicts,
        use_cooldown=False,
    )


def solve_greedy_ratio_cg(
    rules: list[Rule],
    nodes: list[CandidateNode],
    graph: nx.Graph,
    power_budget_w: float,
    device_states: dict[str, DeviceState],
    timestamp: int,
    config: CoordinationConfig = DEFAULT_CONFIG,
    semantic_conflicts: Optional[SemanticConflictSet] = None,
) -> SolverOutput:
    """Baseline 3: Conflict graph + greedy by value-to-power ratio (W / p)."""
    return _solve_greedy_internal(
        rules,
        nodes,
        graph,
        power_budget_w,
        device_states,
        timestamp,
        config,
        sort_mode="ratio",
        semantic_conflicts=semantic_conflicts,
        use_cooldown=False,
    )


def solve_greedy_local_search(
    rules: list[Rule],
    nodes: list[CandidateNode],
    graph: nx.Graph,
    power_budget_w: float,
    device_states: dict[str, DeviceState],
    timestamp: int,
    config: CoordinationConfig = DEFAULT_CONFIG,
    semantic_conflicts: Optional[SemanticConflictSet] = None,
) -> SolverOutput:
    """Automatic heuristic fallback for N > fallback_rule_threshold or solver timeout."""
    return _solve_greedy_internal(
        rules,
        nodes,
        graph,
        power_budget_w,
        device_states,
        timestamp,
        config,
        sort_mode="local_search",
        semantic_conflicts=semantic_conflicts,
        use_cooldown=True,
    )


def _solve_kcg_ortools(
    nodes: list[CandidateNode],
    graph: nx.Graph,
    power_budget_w: float,
    keep_on_power: dict[str, float],
    on_node_by_dev: dict[str, CandidateNode],
    off_node_by_dev: dict[str, CandidateNode],
    retain_w: dict[str, float],
    locked_cooldown: set[str],
    config: CoordinationConfig,
    eps: float,
    lam: float,
    sem: SemanticConflictSet,
) -> Optional[tuple[set[str], set[str]]]:
    solver = pywraplp.Solver.CreateSolver("CBC")
    if solver is None:
        return None
    if config.solver_timeout_ms > 0:
        solver.SetTimeLimit(max(10, int(config.solver_timeout_ms)))

    y: dict[str, object] = {}
    for n in nodes:
        ub = 0 if n.node_id in locked_cooldown else 1
        y[n.node_id] = solver.IntVar(0, ub, f"y_{n.node_id}")

    keep_var: dict[str, object] = {}
    for dev in keep_on_power:
        if dev not in on_node_by_dev:
            keep_var[dev] = solver.IntVar(0, 1, f"keep_{dev}")

    # Stateful ON/OFF link constraints for currently-ON devices
    for dev in keep_on_power:
        has_on = dev in on_node_by_dev
        has_off = dev in off_node_by_dev
        if has_on and has_off:
            # Already direct conflict edge guarantees <= 1; add == 1 unless shedding needed
            on_id = on_node_by_dev[dev].node_id
            off_id = off_node_by_dev[dev].node_id
            if on_id not in locked_cooldown and off_id not in locked_cooldown:
                solver.Add(y[on_id] + y[off_id] <= 1)
        elif has_off and not has_on:
            solver.Add(keep_var[dev] + y[off_node_by_dev[dev].node_id] <= 1)

    # Power budget constraint (never double-counts devices)
    power_terms = [n.power_w * y[n.node_id] for n in nodes if n.power_w > 0]
    for dev, k_var in keep_var.items():
        power_terms.append(keep_on_power[dev] * k_var)
    if power_terms:
        solver.Add(solver.Sum(power_terms) <= power_budget_w)

    # Conflict graph independent set constraints
    for u_id, v_id in graph.edges():
        solver.Add(y[u_id] + y[v_id] <= 1)

    # Semantic conflict constraints between auxiliary keep_on devices and candidate nodes
    for dev, k_var in keep_var.items():
        for n in nodes:
            if n.target_device == dev:
                continue
            if conflict_type((dev, "ON"), (n.target_device, n.action), sem) is not None:
                solver.Add(k_var + y[n.node_id] <= 1)

    # Objective: maximize sum(W_k * y_k) - eps * sum(p_k * y_k) - lam * sum(s_k * y_k)
    objective = solver.Objective()
    for n in nodes:
        coeff = n.solver_weight - eps * n.power_w - lam * n.causes_switch
        objective.SetCoefficient(y[n.node_id], coeff)
    for dev, k_var in keep_var.items():
        objective.SetCoefficient(k_var, retain_w.get(dev, 0.0))
    objective.SetMaximization()

    status = solver.Solve()
    if status != pywraplp.Solver.OPTIMAL:
        return None

    selected_ids = {n.node_id for n in nodes if y[n.node_id].solution_value() > 0.5}
    kept_on: set[str] = set()
    for dev in keep_on_power:
        if dev in on_node_by_dev:
            if on_node_by_dev[dev].node_id in selected_ids:
                kept_on.add(dev)
        else:
            if keep_var[dev].solution_value() > 0.5:
                kept_on.add(dev)
    return selected_ids, kept_on


def _solve_kcg_pulp(
    nodes: list[CandidateNode],
    graph: nx.Graph,
    power_budget_w: float,
    keep_on_power: dict[str, float],
    on_node_by_dev: dict[str, CandidateNode],
    off_node_by_dev: dict[str, CandidateNode],
    retain_w: dict[str, float],
    locked_cooldown: set[str],
    config: CoordinationConfig,
    eps: float,
    lam: float,
    sem: SemanticConflictSet,
) -> Optional[tuple[set[str], set[str]]]:
    prob = pulp.LpProblem("KCG_ILP", pulp.LpMaximize)
    y = {
        n.node_id: pulp.LpVariable(
            f"y_{i}", lowBound=0, upBound=(0 if n.node_id in locked_cooldown else 1), cat="Binary"
        )
        for i, n in enumerate(nodes)
    }
    keep_var = {
        dev: pulp.LpVariable(f"keep_{i}", lowBound=0, upBound=1, cat="Binary")
        for i, dev in enumerate(keep_on_power)
        if dev not in on_node_by_dev
    }

    obj_expr = []
    for n in nodes:
        coeff = n.solver_weight - eps * n.power_w - lam * n.causes_switch
        obj_expr.append(coeff * y[n.node_id])
    for dev, k_var in keep_var.items():
        obj_expr.append(retain_w.get(dev, 0.0) * k_var)
    prob += pulp.lpSum(obj_expr)

    power_terms = [n.power_w * y[n.node_id] for n in nodes if n.power_w > 0]
    for dev, k_var in keep_var.items():
        power_terms.append(keep_on_power[dev] * k_var)
    if power_terms:
        prob += pulp.lpSum(power_terms) <= power_budget_w

    for u_id, v_id in graph.edges():
        prob += y[u_id] + y[v_id] <= 1

    for dev in keep_on_power:
        if dev in off_node_by_dev and dev not in on_node_by_dev:
            prob += keep_var[dev] + y[off_node_by_dev[dev].node_id] <= 1
    for dev, k_var in keep_var.items():
        for n in nodes:
            if n.target_device != dev and conflict_type((dev, "ON"), (n.target_device, n.action), sem) is not None:
                prob += k_var + y[n.node_id] <= 1

    cmd = pulp.PULP_CBC_CMD(msg=False, timeLimit=max(0.05, config.solver_timeout_ms / 1000.0))
    status = prob.solve(cmd)
    if status != pulp.LpStatusOptimal:
        return None

    selected_ids = {n.node_id for n in nodes if (pulp.value(y[n.node_id]) or 0.0) > 0.5}
    kept_on: set[str] = set()
    for dev in keep_on_power:
        if dev in on_node_by_dev:
            if on_node_by_dev[dev].node_id in selected_ids:
                kept_on.add(dev)
        elif (pulp.value(keep_var[dev]) or 0.0) > 0.5:
            kept_on.add(dev)
    return selected_ids, kept_on


def solve_kcg_ilp(
    rules: list[Rule],
    nodes: list[CandidateNode],
    graph: nx.Graph,
    power_budget_w: float,
    device_states: dict[str, DeviceState],
    timestamp: int,
    config: CoordinationConfig = DEFAULT_CONFIG,
    semantic_conflicts: Optional[SemanticConflictSet] = None,
    enable_tie_break: bool = True,
    enable_switching_penalty: bool = True,
    enable_cooldown: bool = True,
) -> SolverOutput:
    """Solve Knapsack with Conflict Graph ILP with automatic heuristic fallback."""
    sem = DEFAULT_SEMANTIC_CONFLICTS if semantic_conflicts is None else semantic_conflicts
    if len(rules) > config.fallback_rule_threshold:
        return solve_greedy_local_search(
            rules, nodes, graph, power_budget_w, device_states, timestamp, config, sem
        )

    keep_on_power, on_node_by_dev, off_node_by_dev = _collect_keep_on_devices(
        nodes, device_states, rules
    )

    locked_cooldown: set[str] = set()
    if enable_cooldown and config.cooldown_seconds > 0:
        for n in nodes:
            if (
                n.causes_switch == 1
                and not n.is_safety_critical
                and _device_on_cooldown(n.target_device, device_states, timestamp, config.cooldown_seconds)
            ):
                locked_cooldown.add(n.node_id)

    retain_w = _retention_weights(nodes, keep_on_power, off_node_by_dev, power_budget_w, sem)
    eps = config.power_tie_break_eps if enable_tie_break else 0.0
    lam = config.switching_penalty_lambda if enable_switching_penalty else 0.0

    res: Optional[tuple[set[str], set[str]]] = None
    solver_used = "greedy_local_search_fallback"
    if config.solver_backend == "pulp" and _PULP_AVAILABLE:
        res = _solve_kcg_pulp(
            nodes, graph, power_budget_w, keep_on_power, on_node_by_dev, off_node_by_dev,
            retain_w, locked_cooldown, config, eps, lam, sem
        )
        solver_used = "pulp_cbc"
    elif _ORTOOLS_AVAILABLE:
        res = _solve_kcg_ortools(
            nodes, graph, power_budget_w, keep_on_power, on_node_by_dev, off_node_by_dev,
            retain_w, locked_cooldown, config, eps, lam, sem
        )
        solver_used = "ortools_cbc"
    elif _PULP_AVAILABLE:
        res = _solve_kcg_pulp(
            nodes, graph, power_budget_w, keep_on_power, on_node_by_dev, off_node_by_dev,
            retain_w, locked_cooldown, config, eps, lam, sem
        )
        solver_used = "pulp_cbc"

    if res is None:
        return solve_greedy_local_search(
            rules, nodes, graph, power_budget_w, device_states, timestamp, config, sem
        )

    selected_node_ids, kept_on_devices = res
    total_power = _compute_total_active_power(nodes, selected_node_ids, kept_on_devices, keep_on_power)
    sel_rules, rej_conflict, queued_res = _classify_unselected(
        rules, nodes, graph, selected_node_ids, kept_on_devices, locked_cooldown, sem
    )
    cmds = _build_dispatch_commands(
        rules, nodes, selected_node_ids, set(keep_on_power.keys()), kept_on_devices
    )
    return SolverOutput(
        selected_node_ids=selected_node_ids,
        selected_rules=sel_rules,
        rejected_by_conflict=rej_conflict,
        queued_by_resource=queued_res,
        dispatch_commands=cmds,
        kept_on_devices=kept_on_devices,
        total_allocated_power_w=round(total_power, 4),
        conflict_count=0,
        overload=total_power > power_budget_w + 1e-6,
        solver_used=solver_used,
    )


def warmup_solver() -> None:
    """Warm up the in-process C++ MIP solver once to eliminate cold-start latency."""
    if not _ORTOOLS_AVAILABLE:
        return
    s = pywraplp.Solver.CreateSolver("CBC")
    if s is None:
        return
    x = s.IntVar(0, 1, "x")
    y = s.IntVar(0, 1, "y")
    s.Add(x + y <= 1)
    s.Maximize(x + 2 * y)
    s.Solve()
