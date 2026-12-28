"""Pydantic schemas and defaults shared across API, simulator, dashboard, and tests."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field

DEFAULT_DEVICE_POWERS: dict[str, float] = {
    "AC": 1500.0,
    "Ventilation": 500.0,
    "Dehumidifier": 800.0,
    "Lamp": 300.0,
    "WaterHeater": 1200.0,
    "Heater": 1500.0,
    "Projector": 400.0,
    "Window": 0.0,
}


class DeviceState(BaseModel):
    state: str = "OFF"
    power_w: float = 0.0
    last_switch_ts: int = 0

    def normalized_state(self) -> str:
        return self.state.strip().upper()


class Rule(BaseModel):
    # Exact REST API contract fields (agent.md Section 5)
    rule_id: str
    target_device: str
    action: str
    base_priority: float = 0.5
    sensor_value: Optional[float] = None
    threshold: Optional[float] = None
    max_deviation: Optional[float] = None
    is_safety_critical: bool = False

    # Optional extended fields for simulator/benchmark/slide calibration
    power_w: Optional[float] = None
    is_boolean_sensor: bool = False
    base_weight: Optional[float] = None
    reference_urgency: Optional[float] = None
    weight_scale: float = 10.0
    condition_active: bool = True
    valid_until_ts: Optional[int] = None
    description: str = ""

    def normalized_action(self) -> str:
        return self.action.strip().upper()


class DispatchCommand(BaseModel):
    target_device: str
    action: str


class CoordinationConfig(BaseModel):
    alpha: float = 0.50
    beta: float = 0.30
    gamma: float = 0.20
    kappa: float = 0.1
    safety_boost: float = 5.0
    aggregation_delta: float = 0.0
    power_tie_break_eps: float = 1e-5
    switching_penalty_lambda: float = 0.05
    cooldown_seconds: int = 0
    fallback_rule_threshold: int = 100
    solver_timeout_ms: float = 50.0
    solver_backend: str = "ortools"  # "ortools" or "pulp"


DEFAULT_CONFIG = CoordinationConfig()


class CandidateNode(BaseModel):
    node_id: str
    target_device: str
    action: str
    power_w: float
    aggregated_weight: float
    solver_weight: float
    rule_ids: list[str]
    rule_weights: dict[str, float]
    is_safety_critical: bool = False
    causes_switch: int = 0


class QueuedRuleView(BaseModel):
    rule: Rule
    enter_ts: int
    wait_minutes: float
    urgency: float
    aging_factor: float
    current_weight: float


class CoordinationRequest(BaseModel):
    """Exact REST request contract for POST /api/v1/coordinate."""

    timestamp: int
    power_budget_w: float = 3000.0
    current_device_states: dict[str, DeviceState] = Field(default_factory=dict)
    triggered_rules: list[Rule] = Field(default_factory=list)


class CoordinationResponse(BaseModel):
    """Exact REST response contract for POST /api/v1/coordinate."""

    decision_latency_ms: float
    total_allocated_power_w: float
    selected_rules: list[str]
    rejected_by_conflict: list[str]
    queued_by_resource: list[str]
    dispatch_commands: list[DispatchCommand]


class CoordinationDetailResult(CoordinationResponse):
    """Extended result for internal Python callers (simulator, dashboard, tests)."""

    selected_total_weight: float = 0.0
    selected_aggregated_weight: float = 0.0
    rule_weights: dict[str, float] = Field(default_factory=dict)
    updated_device_states: dict[str, DeviceState] = Field(default_factory=dict)
    actual_dispatched_commands: list[DispatchCommand] = Field(default_factory=list)
    raw_command_count: int = 0
    state_switches: int = 0
    conflict_count: int = 0
    overload: bool = False
    waiting_queue: list[QueuedRuleView] = Field(default_factory=list)
    graph_nodes: list[dict[str, Any]] = Field(default_factory=list)
    graph_edges: list[dict[str, Any]] = Field(default_factory=list)
    solver_used: str = "ortools_cbc"
    fcfs_trace: list[dict[str, Any]] = Field(default_factory=list)

    def to_api_response(self) -> CoordinationResponse:
        """Project to strict REST contract schema."""
        return CoordinationResponse(
            decision_latency_ms=self.decision_latency_ms,
            total_allocated_power_w=self.total_allocated_power_w,
            selected_rules=self.selected_rules,
            rejected_by_conflict=self.rejected_by_conflict,
            queued_by_resource=self.queued_by_resource,
            dispatch_commands=self.dispatch_commands,
        )
