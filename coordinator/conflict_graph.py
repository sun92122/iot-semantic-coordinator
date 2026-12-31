"""Device-action aggregation layer and NetworkX conflict graph builder."""

from __future__ import annotations

import math
from typing import Any, Iterable, Optional

import networkx as nx

from coordinator.models import (
    DEFAULT_CONFIG,
    DEFAULT_DEVICE_POWERS,
    CandidateNode,
    CoordinationConfig,
    DeviceState,
    Rule,
)

ActionKey = tuple[str, str]
SemanticConflictSet = frozenset[tuple[ActionKey, ActionKey]]

_RAW_SEMANTIC_PAIRS: list[tuple[ActionKey, ActionKey]] = [
    (("AC", "ON"), ("Window", "OPEN")),
    (("Heater", "ON"), ("AC", "ON")),
    (("Heater", "ON"), ("Window", "OPEN")),
    (("Dehumidifier", "ON"), ("Window", "OPEN")),
    (("Humidifier", "ON"), ("Dehumidifier", "ON")),
]


def _symmetrize_conflicts(pairs: Iterable[tuple[ActionKey, ActionKey]]) -> SemanticConflictSet:
    out: set[tuple[ActionKey, ActionKey]] = set()
    for (d1, a1), (d2, a2) in pairs:
        k1 = (d1, a1.strip().upper())
        k2 = (d2, a2.strip().upper())
        out.add((k1, k2))
        out.add((k2, k1))
    return frozenset(out)


DEFAULT_SEMANTIC_CONFLICTS: SemanticConflictSet = _symmetrize_conflicts(_RAW_SEMANTIC_PAIRS)


def is_power_consuming_action(action: str) -> bool:
    """Only ON (or active power) actions consume rated device power."""
    return action.strip().upper() == "ON"


def resolve_device_power(
    device: str,
    rules: Iterable[Rule],
    device_states: dict[str, DeviceState],
) -> float:
    """Resolve rated power (W) for a device from live state, rule override, or defaults."""
    if device in device_states and device_states[device].power_w > 0:
        return float(device_states[device].power_w)
    for r in rules:
        if r.target_device == device and r.power_w is not None and r.power_w >= 0:
            return float(r.power_w)
    return float(DEFAULT_DEVICE_POWERS.get(device, 0.0))


def aggregate_device_actions(
    rules: list[Rule],
    rule_weights: dict[str, float],
    current_device_states: dict[str, DeviceState],
    config: CoordinationConfig = DEFAULT_CONFIG,
) -> list[CandidateNode]:
    """Group rules by (device, action) so power is charged ONCE per action node.

    Aggregated weight:
        W_k(t) = max_{i in G_k} W_i(t) + delta * ln(|G_k|)
    """
    grouped: dict[ActionKey, list[Rule]] = {}
    for r in rules:
        key: ActionKey = (r.target_device, r.normalized_action())
        grouped.setdefault(key, []).append(r)

    nodes: list[CandidateNode] = []
    for (device, action), group in grouped.items():
        dev_power = resolve_device_power(device, group, current_device_states)
        node_power = dev_power if is_power_consuming_action(action) else 0.0

        r_weights = {r.rule_id: float(rule_weights[r.rule_id]) for r in group}
        max_w = max(r_weights.values())
        bonus = config.aggregation_delta * math.log(len(group)) if len(group) > 1 else 0.0
        agg_weight = max_w + bonus

        is_safety = any(r.is_safety_critical for r in group)
        # For slide-calibrated rules (base_weight != None), safety boost is injected
        # strictly into solver_weight so display weights remain exact while guaranteeing
        # safety-critical rules can never be overridden by aged convenience rules.
        has_base_weight_safety = any(
            r.is_safety_critical and r.base_weight is not None for r in group
        )
        if has_base_weight_safety:
            max_scale = max(
                r.weight_scale for r in group if r.is_safety_critical and r.base_weight is not None
            )
            solver_weight = agg_weight + max_scale * config.safety_boost
        else:
            solver_weight = agg_weight

        cur_state = (
            current_device_states[device].normalized_state()
            if device in current_device_states
            else "OFF"
        )
        causes_switch = 1 if cur_state != action else 0

        nodes.append(
            CandidateNode(
                node_id=f"{device}:{action}",
                target_device=device,
                action=action,
                power_w=node_power,
                aggregated_weight=agg_weight,
                solver_weight=solver_weight,
                rule_ids=[r.rule_id for r in group],
                rule_weights=r_weights,
                is_safety_critical=is_safety,
                causes_switch=causes_switch,
            )
        )
    return nodes


def conflict_type(
    a: ActionKey,
    b: ActionKey,
    semantic_conflicts: Optional[SemanticConflictSet] = None,
) -> Optional[str]:
    """Return 'direct', 'semantic', or None for two (device, action) pairs."""
    sem = DEFAULT_SEMANTIC_CONFLICTS if semantic_conflicts is None else semantic_conflicts
    if a[0] == b[0] and a[1] != b[1]:
        return "direct"
    if (a, b) in sem:
        return "semantic"
    return None


def build_conflict_graph(
    nodes: list[CandidateNode],
    semantic_conflicts: Optional[SemanticConflictSet] = None,
) -> nx.Graph:
    """Build undirected NetworkX conflict graph G=(V, E) over aggregated CandidateNodes."""
    g = nx.Graph()
    for n in nodes:
        g.add_node(
            n.node_id,
            target_device=n.target_device,
            action=n.action,
            power_w=n.power_w,
            weight=n.aggregated_weight,
            solver_weight=n.solver_weight,
            rule_ids=n.rule_ids,
            is_safety_critical=n.is_safety_critical,
        )

    for i in range(len(nodes)):
        u = nodes[i]
        u_key = (u.target_device, u.action)
        for j in range(i + 1, len(nodes)):
            v = nodes[j]
            v_key = (v.target_device, v.action)
            ctype = conflict_type(u_key, v_key, semantic_conflicts)
            if ctype is not None:
                g.add_edge(u.node_id, v.node_id, conflict_type=ctype)
    return g


def export_rule_conflict_graph(
    rules: list[Rule],
    rule_weights: dict[str, float],
    selected_ids: set[str],
    rejected_ids: set[str],
    queued_ids: set[str],
    semantic_conflicts: Optional[SemanticConflictSet] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Export rule-level graph nodes and conflict edges for Dashboard visualization."""
    g_nodes: list[dict[str, Any]] = []
    for r in rules:
        if r.rule_id in selected_ids:
            status = "selected"
        elif r.rule_id in rejected_ids:
            status = "conflict"
        elif r.rule_id in queued_ids:
            status = "queued"
        else:
            status = "excluded"
        act = r.normalized_action()
        g_nodes.append(
            {
                "id": r.rule_id,
                "label": f"{r.rule_id}\n{r.target_device} {act}\nW={rule_weights.get(r.rule_id, 0.0):.2f}",
                "rule_id": r.rule_id,
                "device": r.target_device,
                "action": act,
                "weight": round(rule_weights.get(r.rule_id, 0.0), 4),
                "power_w": float(
                    (r.power_w if r.power_w is not None else DEFAULT_DEVICE_POWERS.get(r.target_device, 0.0))
                    if is_power_consuming_action(act)
                    else 0.0
                ),
                "is_safety_critical": r.is_safety_critical,
                "status": status,
                "node_group": f"{r.target_device}:{act}",
                "description": r.description,
            }
        )

    g_edges: list[dict[str, Any]] = []
    for i in range(len(rules)):
        u = rules[i]
        u_key = (u.target_device, u.normalized_action())
        for j in range(i + 1, len(rules)):
            v = rules[j]
            v_key = (v.target_device, v.normalized_action())
            ctype = conflict_type(u_key, v_key, semantic_conflicts)
            if ctype is not None:
                g_edges.append(
                    {
                        "id": f"{u.rule_id}__{v.rule_id}",
                        "source": u.rule_id,
                        "target": v.rule_id,
                        "conflict_type": ctype,
                    }
                )
    return g_nodes, g_edges
