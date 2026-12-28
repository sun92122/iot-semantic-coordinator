# Resource-Aware Semantic Rule Coordination Using Conflict Graphs in oneM2M IoT Systems

A **Single Source of Truth** Python FastAPI Sidecar, offline 24-hour evaluation simulator, offline-first interactive Web Demo Dashboard, and dependency-free Java 8 Eclipse OM2M integration module extending Lab 7's `Semantic IPE` with **Knapsack with Conflict Graph Integer Linear Programming (KCG-ILP)**, adaptive dynamic weighting, and starvation-free waiting queues.

---

## Architecture & Directory Layout

```text
FINAL/
├── coordinator/                 # Shared core decision engine (Single Source of Truth)
│   ├── models.py                # Pydantic schemas & REST contract (POST /api/v1/coordinate)
│   ├── weight_engine.py         # Adaptive W_i(t) = αP + βU(t) + γF(t) + safety boost
│   ├── conflict_graph.py        # Device-action aggregation & NetworkX conflict graph
│   ├── solver.py                # KCG-ILP (OR-Tools CBC / PuLP), baselines 1-4, fallback
│   ├── queue_manager.py         # WaitingQueueManager, ActionDispatcherPy, CoordinationEngine
│   └── api.py                   # FastAPI Sidecar Server (:8000) & Dashboard routes (/ui)
├── simulator/                   # Offline evaluation harness
│   ├── scenarios.py             # Scenarios A–D (incl. 24h / 1,440-step smart classroom)
│   ├── runner.py                # Batch runner for 5 baselines × 6 metrics
│   ├── plot_results.py          # Generates report-ready PNG/SVG charts
│   └── results/                 # benchmark_summary.json, benchmark_metrics.csv, figures/
├── dashboard/                   # Offline-first Web Demo Dashboard (zero external CDNs)
│   ├── app.py                   # Optional launcher (--port 8000 or 8501)
│   └── static/                  # HTML/CSS/JS + vendored Chart.js & Cytoscape.js
├── om2m_integration/            # Eclipse OM2M Semantic IPE glue code (Java 8, JDK only)
│   ├── CoordinatorClient.java   # Pure HttpURLConnection client + built-in JSON parser
│   ├── ActionDispatcher.java    # Deduplication & state-diffing oneM2M m2m:cin sender
│   ├── sample_rules.sparql      # Extended Lab 7 Apache Jena SPARQL rule definitions
│   └── Om2mIntegrationSelfTest.java
├── tests/                       # Pytest golden regression, API contract, & hygiene tests
├── requirements.txt
└── pyproject.toml
```

---

## Quick Start

### 1. Environment Setup (`uv` + Python 3.12)

```bash
uv sync
```

This repository includes `.python-version` (`3.12`), `pyproject.toml`, and `uv.lock`.

### 2. Run Automated Tests (Golden Scenarios, REST Contract & Hygiene)

```bash
uv run pytest -v
```

Validates:
- **Scenario A (Lab 7 Semantic Conflict)**: `Proposed` selects `{R2, R3, R5}` (`W=15`, `0%` conflict, `2` deduplicated commands); `FCFS` sends `5` commands with AC flickering (`ON -> OFF -> OFF -> ON`).
- **Scenario B (3,000 W Budget & Tie-Break)**: `Proposed` selects `{R1, R2, R4}` (`2,300 W`, `W=24`) over `{R2, R3, R4, R5}` (`2,800 W`, `W=24`).
- **Scenario B Q&A Variant (`2,000 W`)**: `Proposed` selects `{R2, R3, R4}` (`1,600 W`, `W=21`); `AC` and `WaterHeater` queued.
- **Scenario C (Aging & AC Release)**: `+5 min` × 2 raises `F(t)` and `W(t)` monotonically while keeping `AC` bounded below safety rules; releasing `AC` schedules `{R3, R5}` to `2,800 W / 3,000 W`.
- **Performance & Safety**: Double-triggered `AC ON` counts `1,500 W` once; semantic conflicts (`AC ON` vs `Window OPEN`, `Heater ON` vs `AC ON`) yield `0%` conflicts; mean latency `< 10 ms` for `N <= 30`; automatic `Greedy + Local Search` fallback for `N > 100`.
- **Offline & OSGi Hygiene**: Zero external CDN URLs in `dashboard/static/`; zero third-party JARs or non-`java.*` imports in `om2m_integration/`.

### 3. Run 24-Hour Benchmark Simulator & Generate Charts

```bash
uv run iot-simulate
uv run iot-plot
```

Latest 24-hour (1,440-step, `3,000 W` budget) results (`simulator/results/benchmark_metrics.csv`):

| Method | Conflict % | Mean Lat (ms) | P95 Lat (ms) | Sw/hr | Sat % | Util % | Overloads | Mean Wait (min) | Max Wait (min) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| FCFS (Lab 7) | 1.19 | 0.04 | 0.06 | 19.42 | 100.0 | 108.8 | 323 | 0.00 | 0.00 |
| Static Priority + CG | 0.00 | 0.05 | 0.07 | 27.75 | 98.3 | 90.4 | 0 | 3.85 | 30.00 |
| Greedy (W/p) + CG | 0.00 | 0.05 | 0.07 | 19.92 | 99.2 | 68.9 | 0 | 6.19 | 30.00 |
| Static-Weight ILP | 0.00 | 0.33 | 0.79 | 19.33 | 99.0 | 89.3 | 0 | 5.42 | 30.00 |
| **Proposed Method** | **0.00** | **0.29** | **0.47** | **11.50** | **99.6** | **84.5** | **0** | **4.79** | **13.00** |

Generated PNG + SVG figures in `simulator/results/figures/`:
- `baseline_metrics_comparison.{png,svg}`
- `classroom_24h_power_trace.{png,svg}`
- `waiting_time_ablation.{png,svg}`
- `scalability_latency_curve.{png,svg}`

### 4. Start the Sidecar API & Live Web Demo Dashboard

```bash
uv run start                 # Default: http://127.0.0.1:8000/ui
# or:
uv run main.py               # Same entrypoint via main.py
uv run iot-demo --port 8501  # Custom port
```

API endpoints:
- `POST /api/v1/coordinate` — strict REST contract for Eclipse OM2M Semantic IPE
- `GET /api/v1/health` — sidecar health check
- `GET /ui` — offline-first interactive Web Demo Dashboard (with `Mock OM2M` toggle, `Before: FCFS` / `After: Proposed`, live Cytoscape.js conflict graph, live Q&A sliders, waiting queue aging bars, and benchmark tab)

### 5. Deploy to GitHub Pages (Static Browser Mode)

The dashboard automatically switches between **`Sidecar Live`** (FastAPI + OR-Tools) and **`GitHub Pages Static`** (exact in-browser KCG-ILP engine in `dashboard/static/static_engine.js`).

```bash
uv run --no-sync python scripts/build_gh_pages.py   # Rebuilds docs/
```

See [GITHUB_PAGES_GUIDE.md](GITHUB_PAGES_GUIDE.md) for complete GitHub push & Pages activation steps.

### 6. Compile & Verify Eclipse OM2M Java 8 Integration

```bash
javac -Xlint:all om2m_integration/*.java
java -cp om2m_integration Om2mIntegrationSelfTest          # Offline unit check
java -cp om2m_integration Om2mIntegrationSelfTest --live   # Requires sidecar on :8000
```
