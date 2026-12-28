# Agent Instructions (agent.md)
## Project: Resource-Aware Semantic Rule Coordination Using Conflict Graphs in oneM2M IoT Systems

This file defines the engineering rules, architectural boundaries, mathematical invariants, and verification criteria for AI coding agents working on this repository. Always consult `spec.md`, `IMPLEMENTATION_PLAN.md`, and `DEMO.md` before making structural or algorithmic changes.

---

## 1. Project Summary & Architecture

We extend an existing **Eclipse OM2M** (oneM2M) `Semantic IPE` (Apache Jena / SPARQL) with a **Python FastAPI Sidecar** that resolves semantic rule conflicts and enforces electrical power budgets (default `3,000 W`) via a **Knapsack with Conflict Graph Integer Linear Program (KCG-ILP)**, adaptive dynamic weights, and a starvation-free waiting queue.

### Core Architectural Principle: Single Source of Truth
- **Never** duplicate decision logic across the simulator, live sidecar, and demo dashboard.
- The offline simulator (`simulator/`), live FastAPI sidecar (`coordinator/api.py`), and Web Demo Dashboard (`dashboard/`) **must** import and execute the exact same decision engine in `coordinator/`.
- **Do not** modify oneM2M standard specifications or core Eclipse OM2M OSGi bundles. All coordination logic lives in the Python sidecar, invoked from Java via localhost REST (`POST /api/v1/coordinate`).

### Service Topology & Local Ports
| Service | Stack | Port / Endpoint |
| :--- | :--- | :--- |
| Eclipse OM2M IN-CSE | Java / OSGi | `http://localhost:8080` (`/webpage`) |
| Eclipse OM2M MN-CSE | Java / OSGi | `http://localhost:8282` |
| Coordination Sidecar | Python 3.11+ / FastAPI | `http://localhost:8000` (`/api/v1/coordinate`) |
| Web Demo Dashboard | Streamlit or FastAPI + HTML/JS | `http://localhost:8501` or `http://localhost:8000/ui` |

---

## 2. Repository Structure

```text
iot-semantic-coordinator/
├── coordinator/                 # Shared core decision engine (Single Source of Truth)
│   ├── models.py                # Pydantic / dataclass schemas: Rule, DeviceState, CoordinationResult
│   ├── weight_engine.py         # Adaptive weights W(t) = αP + βU(t) + γF(t) + safety boost
│   ├── conflict_graph.py        # Device-action aggregation & NetworkX conflict graph builder
│   ├── solver.py                # KCG-ILP (PuLP/OR-Tools) + Greedy/Static/FCFS baselines + fallback
│   ├── queue_manager.py         # Waiting queue, aging, expiration pruning, cooldown lock
│   └── api.py                   # FastAPI sidecar server exposing POST /api/v1/coordinate
├── simulator/                   # Offline evaluation harness
│   ├── scenarios.py             # Scenarios A–D (including 24h / 1,440-step smart classroom trace)
│   ├── runner.py                # Batch runner for all 5 baselines & 6 metrics
│   └── plot_results.py          # Generates report-ready PNG/SVG charts
├── dashboard/                   # Live interactive demo UI (offline-capable local assets)
├── om2m_integration/            # Java / OSGi glue code for Eclipse OM2M Semantic IPE
│   ├── CoordinatorClient.java   # Uses ONLY JDK built-in HttpURLConnection
│   ├── ActionDispatcher.java    # Deduplicates & diffs state before posting oneM2M Control CIN
│   └── sample_rules.sparql      # Extended Lab 7 SPARQL rules
├── tests/                       # Pytest unit & numerical regression tests
└── requirements.txt
```

---

## 3. Hard Technical Constraints

1. **Java / OSGi Dependency Hygiene**: In `om2m_integration/`, use **only JDK built-in `HttpURLConnection`** for HTTP calls to the sidecar. Do not add external third-party HTTP/JSON JAR dependencies that can break Eclipse OM2M OSGi bundle resolution.
2. **Offline-First Dashboard**: All frontend libraries (e.g., Chart.js, Cytoscape.js), CSS, and fonts used by `dashboard/` **must** be vendored and served locally. The demo must run cleanly with Wi-Fi disabled.
3. **Resilient Live Demo Fallback**: Keep a `Mock OM2M` toggle in `dashboard/` that replaces real OM2M HTTP dispatch with a simulated HTTP Request Log while running the real KCG-ILP solver, conflict graph, power meter, and waiting queue.
4. **No Hardcoded Scenario Outputs**: Never hardcode outputs for Demo Scenarios 1–3. Every button click and parameter slider change (e.g., dragging `power_budget_w` from `3000` to `2000` during Q&A) must invoke the real `coordinator/` solver dynamically.

---

## 4. Non-Negotiable Algorithmic Invariants

When implementing or refactoring `coordinator/`, preserve all of the following invariants:

1. **Device-Action Aggregation Before Solving**
   - Normalize rules to `(condition, device, action, power_w, base_priority, is_safety_critical)`.
   - Group active triggered rules and still-valid queued rules by `(device, action)` into candidate nodes $k = (d_k, a_k)$.
   - Charge power $p_k = p(d_k)$ **once** when $a_k = \text{ON}$ and `0 W` when $a_k = \text{OFF}$. Never double-count power when multiple rules request `AC ON`.
   - Aggregate node weight as $W_k(t) = \max_{i \in G_k} W_i(t) + \delta \cdot \ln(|G_k|)$ with default $\delta = 0$ (optional $\delta = 0.05$).

2. **Stateful Power Budget Accounting**
   - Maintain a live **Device State Table**.
   - Include currently `ON` devices not overridden by new rules in the power budget constraint so total active power satisfies $\sum_{d \in \text{ON}} p_d \le P_{\max}$ at every timestep—never treat each timestep as a stateless snapshot starting from `0 W`.

3. **Adaptive Weighting & Safety Override**
   - Compute $W_i(t) = \alpha P_i + \beta U_i(t) + \gamma F_i(t)$ with default $\alpha = 0.50, \beta = 0.30, \gamma = 0.20$ ($\alpha + \beta + \gamma = 1$).
   - Urgency: $U_i(t) = \min(1, |v_i(t) - \theta_i| / \Delta_{i,\max})$ (use `0.5` for boolean sensors like PIR).
   - Bounded Aging: $F_i(t) = 1 - e^{-\kappa \cdot t_{\text{wait}, i}}$ with default $\kappa = 0.1/\text{min}$ so $F_i(t) \in [0, 1]$ strictly.
   - Safety Boost: If `is_safety_critical == True`, add $M_{\text{safe}} = +5.0$ so aged convenience rules can never override safety or overload protection.

4. **Conflict Graph Construction**
   - Add undirected edges $(u, v) \in E$ for **Direct Conflicts** ($d_u = d_v \land a_u \neq a_v$) and **Semantic Conflicts** (e.g., `AC ON` vs `Window OPEN`, `Heater ON` vs `AC ON`).

5. **KCG-ILP Formulation & Fallback**
   - Objective:
     $$\max_y \sum_{k \in V} W_k(t) y_k - \epsilon \sum_{k \in V} p_k y_k - \lambda \sum_{k \in V} s_k y_k$$
     subject to $\sum_{k \in V} p_k y_k \le P_{\max}$, $y_u + y_v \le 1\ \forall (u, v) \in E$, optional cooldown locks ($T_{\text{cool}}$, overridable by safety-critical rules), and $y_k \in \{0, 1\}$.
   - Defaults: $\epsilon = 10^{-5}$ (strict lower-power tie-breaking), $\lambda = 0.05$ (anti-thrashing state-switching penalty).
   - Use `PuLP` (CBC) or `ortools`. Target `< 10 ms` average latency for $N \le 30$. Provide an automatic `Greedy + Local Search` fallback when $N > 100$ or solver timeout is reached.

6. **Waiting Queue & Dispatch Deduplication**
   - Enqueue only rules rejected due to **resource limits** (never enqueue rules rejected due to semantic conflict).
   - Re-evaluate on **events** (device turning `OFF` / releasing power, or new sensor data) and on a **periodic tick** (default `60 s`) that updates $F_i(t)$ and prunes expired rules whose conditions no longer hold.
   - `ActionDispatcher` must deduplicate identical commands and suppress no-op commands when target state equals current device state.

---

## 5. Sidecar REST API Contract

- **Endpoint**: `POST /api/v1/coordinate`
- **Request fields**: `timestamp` (int), `power_budget_w` (number), `current_device_states` (map of device -> `{state, power_w, last_switch_ts}`), `triggered_rules` (list of `{rule_id, target_device, action, base_priority, sensor_value, threshold, max_deviation, is_safety_critical}`).
- **Response fields**: `decision_latency_ms` (float), `total_allocated_power_w` (number), `selected_rules` (list[str]), `rejected_by_conflict` (list[str]), `queued_by_resource` (list[str]), `dispatch_commands` (list of `{target_device, action}`).

Do not rename or drop these fields without updating both `coordinator/api.py` and `om2m_integration/CoordinatorClient.java`.

---

## 6. Baselines & Evaluation Protocol

The simulator (`simulator/runner.py`) must evaluate all **5 distinct baselines** across **Scenarios A–D** and report all **6 metrics**:

- **Baselines**:
  1. `FCFS` (Lab 7 original: no conflict resolution, no power cap, no weights)
  2. `Static Priority + CG` (conflict graph + greedy truncation by static $P$)
  3. `Greedy (W/p) + CG` (conflict graph + greedy by value-to-power ratio, static $P$)
  4. `Static-Weight ILP` (KCG-ILP with fixed $P$, **no** adaptive weights or waiting queue — critical ablation baseline)
  5. `Proposed Method` (KCG-ILP + power tie-break + adaptive $W(t)$ + waiting queue + switching penalty)
- **Metrics**:
  1. `Conflict Rate (%)`
  2. `Decision Latency (ms)` (mean and P95)
  3. `State Switching` (transitions/hour)
  4. `Rule Satisfaction (%)`
  5. `Resource Utilization (%)` (during overloaded demand periods) + `Overload Count`
  6. `Waiting Time` (mean and max ticks/minutes)

---

## 7. Golden Regression Test Cases & Verification Checklist

Every change to `coordinator/` must pass `pytest` including these exact numerical assertions:

1. **Scenario A (Lab 7 Semantic Conflict)**:
   - Input: `32°C`, `85%` humidity, unoccupied, power overload triggering R1–R4 on `AC` and R5 on `Lamp`.
   - Expected (`Proposed`): Selected `{R2, R3, R5}` (total weight `15`), Conflict Rate = `0%`, deduplicated `dispatch_commands` count = `2` (`AC OFF`, `Lamp ON`).
2. **Scenario B (Smart Classroom 3,000 W Budget & Tie-Breaking)**:
   - Input: R1 AC (`1500 W`), R2 Ventilation (`500 W`), R3 Dehumidifier (`800 W`), R4 Lamp (`300 W`), R5 WaterHeater (`1200 W`); total demand `4,300 W`, budget `3,000 W`.
   - Expected (`Proposed`): Selected `{R1, R2, R4}` (`2,300 W`, weight `24`, strictly preferred over weight-24 `{R2, R3, R4, R5}` at `2,800 W`); queued `{R3, R5}`; Overload Count = `0`.
3. **Scenario B Variant (2,000 W Live Q&A Slider)**:
   - Input: Same 5 rules with `power_budget_w = 2000`.
   - Expected (`Proposed`): Selected `{R2, R3, R4}` (`1,600 W`, weight `21`); `AC` queued.
4. **Scenario C / Dynamic Release**:
   - Advancing wait time increases $F(t)$ and $W(t)$ for queued rules while staying below safety-critical rule weights.
   - Turning `AC` OFF releases `1,500 W`, triggering re-evaluation that schedules `R5` (`1,200 W`) and `R3` (`800 W`), bringing total active power to `2,800 W / 3,000 W`.
5. **Performance & Edge Cases**:
   - Double-triggering `AC ON` counts `1,500 W` once (not `3,000 W`).
   - Average `decision_latency_ms < 10 ms` for $N \le 30$ after solver warm-up.

### Pre-Completion Agent Checklist
- [ ] Run `pytest` and verify all golden scenarios pass.
- [ ] Verify `/api/v1/coordinate` schema compatibility if API models changed.
- [ ] Confirm no external CDN URLs were introduced into `dashboard/`.
- [ ] Confirm no third-party JARs were introduced into `om2m_integration/`.
