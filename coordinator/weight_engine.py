"""Adaptive dynamic weighting engine W_i(t) = alpha*P + beta*U(t) + gamma*F(t) + safety boost."""

from __future__ import annotations

import math

from coordinator.models import DEFAULT_CONFIG, CoordinationConfig, Rule


def compute_urgency(rule: Rule) -> float:
    """Compute urgency U_i(t) in [0, 1]. Boolean or unbounded sensors return 0.5."""
    if (
        rule.is_boolean_sensor
        or rule.max_deviation is None
        or rule.max_deviation <= 0
        or rule.sensor_value is None
        or rule.threshold is None
    ):
        return 0.5
    raw = abs(rule.sensor_value - rule.threshold) / rule.max_deviation
    return min(1.0, max(0.0, raw))


def compute_aging(wait_minutes: float, kappa: float = 0.1) -> float:
    """Compute bounded exponential saturation aging factor F_i(t) in [0, 1]."""
    t_wait = max(0.0, wait_minutes)
    if t_wait == 0.0:
        return 0.0
    val = 1.0 - math.exp(-kappa * t_wait)
    return min(1.0, max(0.0, val))


def compute_rule_weight(
    rule: Rule,
    wait_minutes: float = 0.0,
    config: CoordinationConfig = DEFAULT_CONFIG,
    static_only: bool = False,
) -> float:
    """Compute rule weight for either dynamic adaptive mode or static baseline mode.

    When rule.base_weight is None, computes the canonical normalized formula:
        W_i(t) = alpha * P_i + beta * U_i(t) + gamma * F_i(t) + (M_safe if crit else 0)

    When rule.base_weight is provided (for slide-calibrated benchmark scenarios A & B),
    the weight stays anchored at base_weight when urgency == reference_urgency and
    wait_minutes == 0, while still responding dynamically to urgency shifts and aging.
    Safety boost for base_weight rules is applied inside solver_weight during node
    aggregation so reported display weights remain exact (e.g. Scenario A total = 15).
    """
    if static_only:
        if rule.base_weight is not None:
            return float(rule.base_weight)
        w = config.alpha * rule.base_priority
        if rule.is_safety_critical:
            w += config.safety_boost
        return w

    urgency = compute_urgency(rule)
    aging = compute_aging(wait_minutes, kappa=config.kappa)

    if rule.base_weight is None:
        w = (
            config.alpha * rule.base_priority
            + config.beta * urgency
            + config.gamma * aging
        )
        if rule.is_safety_critical:
            w += config.safety_boost
        return w

    u_ref = urgency if rule.reference_urgency is None else rule.reference_urgency
    scale = rule.weight_scale
    return float(
        rule.base_weight
        + scale * config.beta * (urgency - u_ref)
        + scale * config.gamma * aging
    )
