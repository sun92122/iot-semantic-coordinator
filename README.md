# iot-semantic-coordinator

A **Single Source of Truth** Python FastAPI Sidecar, offline 24-hour evaluation simulator, offline-first interactive Web Demo Dashboard, and pure JDK 8 Eclipse OM2M integration module extending Lab 7's `Semantic IPE` with **Knapsack with Conflict Graph Integer Linear Programming (KCG-ILP)**, adaptive dynamic weighting, and starvation-free waiting queues.

- **Live Demo (GitHub Pages Static Mode)**: https://sun92122.github.io/iot-semantic-coordinator/
- **Demo Benchmark Analysis**: [BENCHMARK_ANALYSIS](BENCHMARK_ANALYSIS.md)

---

## 🏗️ Architecture & Algorithm Overview

### System Architecture

![oneM2M System Architecture](onem2m_architecture.png)

The system extends Eclipse OM2M without modifying oneM2M core standards or core OSGi bundles, organized into four layers:

1. **Smart Classroom Device Layer**: Environmental and power sensors (`Temperature`, `Humidity`, `PIR`, `TotalPower`) publish `m2m:cin` telemetry, while actuators (`AC 1,500 W`, `Ventilation 500 W`, `Dehumidifier 800 W`, `Lamp 300 W`, `WaterHeater 1,200 W`) receive deduplicated `Control CIN` commands.
2. **Eclipse OM2M CSE**: `MN-CSE (:8282)` receives sensor data and synchronizes it with `IN-CSE (:8080 /webpage)`, which manages the resource tree, subscriptions, and actuator CIN writes.
3. **Semantic IPE (Java 8 / OSGi) & Webhook Bridge**:
   - **Path A**: Apache Jena / SPARQL produces triggered rules, `CoordinatorClient.java` (pure JDK 8 `HttpURLConnection`, zero third-party JARs) calls `POST /api/v1/coordinate`, and `ActionDispatcher.java` deduplicates and diffs commands before writing `m2m:cin`.
   - **Path B**: Alternatively, oneM2M `m2m:sgn` subscriptions route sensor events directly to `POST /api/v1/om2m/notify` with zero OSGi bundle changes.
4. **Coordination Sidecar (`:8000`, Single Source of Truth)**: A 5-stage engine (`coordinator/`) shared across the offline-first Web Demo Dashboard (`:8000/ui` and `GitHub Pages Static`), the 24-hour evaluation simulator (`simulator/`), and the `pytest` regression suite.

### Algorithm Decision Flow

![Resource-Aware Coordination Decision Flow](algorithm_decision_flow.png)

Each coordination cycle executes a closed-loop **KCG-ILP + Aging** pipeline:

- **Step 1 — Normalization & Device-Action Aggregation**: Groups newly triggered rules and valid queued rules by `(device, action)` so power is charged **once** per action node (`ON` = rated W, `OFF` = `0 W`), with node weight `W_k = max W_i` preventing rule-stacking inflation.
- **Step 2 — Adaptive Dynamic Weighting**: Computes `W_i(t) = 0.5 P_i + 0.3 U_i(t) + 0.2 F_i(t)` using normalized urgency `U_i(t) = min(1, |v - θ| / Δ_max)`, bounded aging `F_i(t) = 1 - e^(-0.1 * t_wait)` in `[0, 1]`, and a `+5.0` safety override boost when `is_safety_critical` is true.
- **Step 3 — Conflict Graph `G = (V, E)`**: Combines candidate actions with active `ON` devices, adding undirected edges for direct mutual exclusions (e.g., `AC ON ↔ AC OFF`) and semantic antagonisms (e.g., `AC ON ↔ Window OPEN`).
- **Step 4 — Scale-Aware Optimization**: Solves the exact KCG-ILP via OR-Tools CBC (`~0.30 ms` mean latency) for `N <= 100` with lower-power tie-breaking (`ε = 1e-5`), switching penalty (`λ = 0.05`), and cooldown locking (`T_cool`); automatically falls back to `Greedy + Local Search` when `N > 100` or on timeout.
- **Outputs & Feedback Loop**: Selected actions (`y_k = 1`) are dispatched via `ActionDispatcher` only when device state changes (`0%` conflicts, `0` overloads); conflict-rejected rules are dropped immediately; power-limited rules enter the `Waiting Queue` for event-driven power-release or periodic `60 s` aging re-evaluation (with expired rules pruned automatically).

---

## 📁 Project Structure

```text
.
├── coordinator/                 # Shared core decision engine (Single Source of Truth)
│   ├── models.py                # Pydantic schemas & REST contract (POST /api/v1/coordinate)
│   ├── weight_engine.py         # Adaptive W_i(t) = αP + βU(t) + γF(t) + safety boost
│   ├── conflict_graph.py        # Device-action aggregation & NetworkX conflict graph
│   ├── solver.py                # KCG-ILP (OR-Tools CBC / PuLP), baselines 1-4 & fallback
│   ├── queue_manager.py         # WaitingQueueManager, ActionDispatcherPy & CoordinationEngine
│   ├── om2m_config.py           # Configurable IN-CSE / MN-CSE settings (.env + env + runtime)
│   ├── om2m_bridge.py           # oneM2M HTTP helpers, CSE probe & m2m:sgn Webhook bridge
│   └── api.py                   # FastAPI Sidecar (:8000), OM2M bridge & Dashboard (/ui)
├── simulator/                   # Offline 24-hour evaluation harness
│   ├── scenarios.py             # Scenarios A–D (incl. 1,440-step classroom) & Demo Scenarios 3–5
│   ├── runner.py                # Batch runner for 5 baselines × metrics
│   ├── plot_results.py          # Report-ready PNG/SVG chart generator
│   └── results/                 # benchmark_summary.json, benchmark_metrics.csv & figures/
├── dashboard/                   # Offline-first Web Demo Dashboard (zero external CDNs)
│   ├── app.py                   # Launcher (--port 8000 or 8501)
│   └── static/                  # HTML/CSS/JS, 12-step PPT deck, presenter.html & static_engine.js
├── docs/                        # GitHub Pages static bundle (auto-built from dashboard/static/)
├── scripts/
│   ├── build_gh_pages.py        # Rebuilds docs/ static site (.nojekyll, data/, figures/)
│   ├── om2m_bootstrap.py        # Idempotent OM2M check/init CLI (om2m-check, om2m-init)
│   └── om2m_sensor_sim.py       # Virtual sensor m2m:cin injector CLI (om2m-sim)
├── om2m_integration/            # Eclipse OM2M Semantic IPE glue code (Java 8, JDK only)
│   ├── CoordinatorClient.java   # Pure HttpURLConnection client & built-in JSON parser
│   ├── ActionDispatcher.java    # Configurable dedup & state-diffing m2m:cin sender
│   ├── SemanticIpeBridge.java   # Pure JDK 8 Jena/SPARQL -> Sidecar -> OM2M bridge & fallback
│   ├── sample_rules.sparql      # Extended Lab 7 Apache Jena SPARQL rules
│   └── Om2mIntegrationSelfTest.java
├── tests/                       # Pytest golden scenarios, API, OM2M & hygiene tests
├── .env.example                 # Eclipse OM2M IN-CSE / MN-CSE configuration template
├── main.py                      # Sidecar & Dashboard entrypoint
├── pyproject.toml               # uv project config & CLI script definitions
├── requirements.txt             # Pip-compatible dependency list
├── LICENSE                      # MIT License
├── onem2m_architecture.png      # System architecture diagram
├── algorithm_decision_flow.png  # KCG-ILP + aging decision flow diagram
├── OM2M_SETUP_GUIDE.md          # From-scratch Eclipse OM2M setup & customization guide (zh-Hant)
└── README.md                    # Project description (this file)
```

---

## 🚀 Usage

### 1. Install dependencies

This repository targets **Python 3.12** (`.python-version`) and is managed with [`uv`](https://docs.astral.sh/uv/):

```bash
uv sync
# Without uv:
# python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
# (On Windows: .venv\Scripts\activate)
```

### 2. Start the Sidecar API & interactive Web Dashboard

```bash
uv run start                 # Default: http://127.0.0.1:8000/ui
# Without uv:
# python main.py

# or:
uv run main.py               # Same entrypoint via main.py
# Without uv:
# python main.py

uv run iot-demo --port 8501  # Custom port
# Without uv:
# python -m dashboard.app --port 8501
```

Key routes:
- `GET /ui` — Offline-first interactive Web Demo Dashboard (5 modes, 5 scenarios, 12-step PPT mode with keyboard shortcuts `←`/`→`/`Space`/`P`/`R`, live Cytoscape.js conflict graph, Q&A sliders, and Sidecar-only OM2M connection drawer)
- `GET /ui/presenter` — Dual-screen Presenter View with speaker notes synced via `BroadcastChannel`
- `POST /api/v1/coordinate` — Strict REST contract for Eclipse OM2M Semantic IPE (Path A)
- `POST /api/v1/reset` — Resets the persistent Waiting Queue of the sidecar engine
- `POST /api/v1/om2m/notify` — oneM2M `m2m:sgn` Subscription Webhook receiver (Path B, handles `vrq: true` handshake & `?dry_run=true`)
- `GET /api/v1/om2m/status` — Current OM2M config, live `IN-CSE` / `MN-CSE` probe, sensor & dispatch state
- `POST /api/v1/om2m/config` — Dynamic runtime update of OM2M connection settings
- `POST /api/v1/om2m/sync_states` — Pulls latest actuator states from `Actuators/*/DATA/la`
- `GET /api/v1/health` — Sidecar health check

### 3. Connect to existing Eclipse OM2M (`MN-CSE` & `IN-CSE`)

For a step-by-step walkthrough starting from a clean Eclipse OM2M installation — including adding custom sensors, devices, rules, and semantic conflicts — see [OM2M_SETUP_GUIDE.md](OM2M_SETUP_GUIDE.md) (繁體中文).

Built-in defaults match standard Eclipse OM2M out of the box (`IN-CSE:8080/~/in-cse/in-name`, `MN-CSE:8282/~/mn-cse/mn-name`, `admin:admin`). To override URLs, origins, or AE/CNT names, copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

**Path B — oneM2M Subscription Webhook (no OSGi rebuild required):**

```bash
uv run om2m-check                          # Read-only IN/MN connectivity & registration check
# Without uv:
# python -m scripts.om2m_bootstrap check

uv run om2m-init --dry-run                 # Preview idempotent resource tree creation
# Without uv:
# python -m scripts.om2m_bootstrap --dry-run

uv run om2m-init                           # Create Sensors (MN), Actuators (IN) & initial CINs
# Without uv:
# python -m scripts.om2m_bootstrap

uv run om2m-init --with-subscriptions      # Register SUBs pointing to /api/v1/om2m/notify (start Sidecar first)
# Without uv:
# python -m scripts.om2m_bootstrap --with-subscriptions

uv run om2m-sim --scenario 1               # Inject virtual sensor m2m:cin readings into MN-CSE
# Without uv:
# python -m scripts.om2m_sensor_sim --scenario 1
```

**Path A — Pure Java 8 Semantic IPE integration (zero third-party JARs, `java.*` imports only):**

```bash
javac -Xlint:all om2m_integration/*.java
java -cp om2m_integration Om2mIntegrationSelfTest          # Offline unit checks
java -cp om2m_integration Om2mIntegrationSelfTest --live   # End-to-end test against :8000 sidecar
```

### 4. Run 24-hour benchmark simulator & generate charts

```bash
uv run iot-simulate
# Without uv:
# python -m simulator.runner

uv run iot-plot
# Without uv:
# python -m simulator.plot_results
```

Latest 24-hour (1,440-step, `3,000 W` budget) results from `simulator/results/benchmark_metrics.csv`:

| Method | Conflict % | Mean Lat (ms) | P95 Lat (ms) | Sw/hr | Sat % | Util % | Overloads | Mean Wait (min) | Max Wait (min) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| FCFS (Lab 7) | 1.19 | 0.04 | 0.06 | 19.42 | 100.0 | 108.8 | 323 | 0.00 | 0.00 |
| Static Priority + CG | 0.00 | 0.05 | 0.07 | 27.75 | 98.3 | 90.4 | 0 | 3.85 | 30.00 |
| Greedy (W/p) + CG | 0.00 | 0.05 | 0.08 | 19.92 | 99.2 | 68.9 | 0 | 6.19 | 30.00 |
| Static-Weight ILP | 0.00 | 0.33 | 0.79 | 19.33 | 99.0 | 89.3 | 0 | 5.42 | 30.00 |
| **Proposed Method** | **0.00** | **0.30** | **0.47** | **11.50** | **99.6** | **84.5** | **0** | **4.79** | **13.00** |

Generated PNG & SVG figures in `simulator/results/figures/`:
- `baseline_metrics_comparison.{png,svg}`
- `classroom_24h_power_trace.{png,svg}`
- `waiting_time_ablation.{png,svg}`
- `scalability_latency_curve.{png,svg}`

### 5. Run automated tests

```bash
uv run pytest -v
# Without uv:
# python -m pytest -v
```

Validates all 30 tests covering golden scenarios (A–C and Demo Scenarios 3–5), REST API contracts, persistent waiting queue behavior, Eclipse OM2M config/bootstrap/webhook integration, Python-vs-JS numerical parity, zero external CDN URLs in `dashboard/static/` & `docs/`, and pure JDK 8 hygiene in `om2m_integration/`.

### 6. Build static bundle for GitHub Pages

The dashboard automatically switches between **`Sidecar Live`** (FastAPI + OR-Tools) and **`GitHub Pages Static`** (exact in-browser KCG-ILP engine in `dashboard/static/static_engine.js`):

```bash
uv run build-pages   # Rebuilds docs/ from dashboard/static/ and simulator/results/
# Without uv:
# python -m scripts.build_gh_pages
```

---

## 👤 Authors

- Developed by **洪嘉妤、薛皓陽、蔡皓宇**
- Co-authored-by **Antigravity (Google DeepMind, Gemini Neon)**

---

## 📄 License

This project is licensed under the [MIT License](LICENSE) — Copyright (c) 2026 [sun92122](https://github.com/sun92122).
