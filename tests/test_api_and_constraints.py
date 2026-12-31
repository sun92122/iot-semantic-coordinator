"""REST API contract tests and repository hygiene constraint tests."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from coordinator.api import app

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_api_coordinate_exact_contract():
    client = TestClient(app)
    payload = {
        "timestamp": 1733804254,
        "power_budget_w": 3000,
        "current_device_states": {
            "AC": {"state": "ON", "power_w": 1500, "last_switch_ts": 1733803000},
            "Ventilation": {"state": "OFF", "power_w": 500, "last_switch_ts": 1733803600},
            "Dehumidifier": {"state": "OFF", "power_w": 800, "last_switch_ts": 1733801000},
            "Lamp": {"state": "OFF", "power_w": 300, "last_switch_ts": 1733802000},
            "WaterHeater": {"state": "OFF", "power_w": 1200, "last_switch_ts": 1733800000},
        },
        "triggered_rules": [
            {
                "rule_id": "R1",
                "target_device": "AC",
                "action": "ON",
                "base_priority": 0.8,
                "sensor_value": 32.0,
                "threshold": 30.0,
                "max_deviation": 10.0,
                "is_safety_critical": False,
            },
            {
                "rule_id": "R3",
                "target_device": "AC",
                "action": "OFF",
                "base_priority": 1.0,
                "sensor_value": 3200.0,
                "threshold": 3000.0,
                "max_deviation": 1000.0,
                "is_safety_critical": True,
            },
            {
                "rule_id": "R5",
                "target_device": "Lamp",
                "action": "ON",
                "base_priority": 0.6,
                "sensor_value": 1.0,
                "threshold": 0.5,
                "max_deviation": 1.0,
                "is_safety_critical": False,
            },
        ],
    }

    resp = client.post("/api/v1/coordinate", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    expected_keys = {
        "decision_latency_ms",
        "total_allocated_power_w",
        "selected_rules",
        "rejected_by_conflict",
        "queued_by_resource",
        "dispatch_commands",
    }
    assert set(data.keys()) == expected_keys
    assert set(data["selected_rules"]) == {"R3", "R5"}
    assert data["rejected_by_conflict"] == ["R1"]
    assert data["queued_by_resource"] == []
    assert data["total_allocated_power_w"] == 300.0
    assert {c["target_device"] for c in data["dispatch_commands"]} == {"AC", "Lamp"}


def test_api_coordinate_persistent_queue_release():
    client = TestClient(app)
    r_reset = client.post("/api/v1/reset")
    assert r_reset.status_code == 200
    assert r_reset.json() == {"status": "reset"}

    # Step 1 (t0): Scenario B (3,000 W) -> selects {R1, R2, R4} (2,300 W), queues {R3, R5}
    t0 = 1733805000
    payload_step1 = {
        "timestamp": t0,
        "power_budget_w": 3000,
        "current_device_states": {
            "AC": {"state": "OFF", "power_w": 1500, "last_switch_ts": t0 - 600},
            "Ventilation": {"state": "OFF", "power_w": 500, "last_switch_ts": t0 - 600},
            "Dehumidifier": {"state": "OFF", "power_w": 800, "last_switch_ts": t0 - 600},
            "Lamp": {"state": "OFF", "power_w": 300, "last_switch_ts": t0 - 600},
            "WaterHeater": {"state": "OFF", "power_w": 1200, "last_switch_ts": t0 - 600},
        },
        "triggered_rules": [
            {"rule_id": "R1", "target_device": "AC", "action": "ON", "base_priority": 0.80, "base_weight": 9.0, "sensor_value": 33.0, "threshold": 26.0, "max_deviation": 10.0, "reference_urgency": 0.7, "is_safety_critical": False},
            {"rule_id": "R2", "target_device": "Ventilation", "action": "ON", "base_priority": 0.85, "base_weight": 8.0, "sensor_value": 1100.0, "threshold": 800.0, "max_deviation": 600.0, "reference_urgency": 0.5, "is_safety_critical": False},
            {"rule_id": "R3", "target_device": "Dehumidifier", "action": "ON", "base_priority": 0.65, "base_weight": 6.0, "sensor_value": 78.0, "threshold": 65.0, "max_deviation": 26.0, "reference_urgency": 0.5, "is_safety_critical": False},
            {"rule_id": "R4", "target_device": "Lamp", "action": "ON", "base_priority": 0.60, "base_weight": 7.0, "is_boolean_sensor": True, "is_safety_critical": False},
            {"rule_id": "R5", "target_device": "WaterHeater", "action": "ON", "base_priority": 0.35, "base_weight": 3.0, "sensor_value": 48.0, "threshold": 55.0, "max_deviation": 20.0, "reference_urgency": 0.35, "is_safety_critical": False},
        ],
    }
    res1 = client.post("/api/v1/coordinate", json=payload_step1).json()
    assert set(res1["selected_rules"]) == {"R1", "R2", "R4"}
    assert res1["total_allocated_power_w"] == 2300.0
    assert set(res1["queued_by_resource"]) == {"R3", "R5"}

    # Step 2 (t0 + 600s): AC turned OFF (releases 1,500 W), no new triggered rules -> schedules {R3, R5}
    payload_step2 = {
        "timestamp": t0 + 600,
        "power_budget_w": 3000,
        "current_device_states": {
            "AC": {"state": "OFF", "power_w": 1500, "last_switch_ts": t0 + 600},
            "Ventilation": {"state": "ON", "power_w": 500, "last_switch_ts": t0},
            "Dehumidifier": {"state": "OFF", "power_w": 800, "last_switch_ts": t0 - 600},
            "Lamp": {"state": "ON", "power_w": 300, "last_switch_ts": t0},
            "WaterHeater": {"state": "OFF", "power_w": 1200, "last_switch_ts": t0 - 600},
        },
        "triggered_rules": [],
    }
    res2 = client.post("/api/v1/coordinate", json=payload_step2).json()
    assert set(res2["selected_rules"]) == {"R3", "R5"}
    assert res2["total_allocated_power_w"] == 2800.0
    assert res2["queued_by_resource"] == []


def test_api_demo_flow_end_to_end():
    client = TestClient(app)

    r_reset = client.post("/api/v1/demo/reset")
    assert r_reset.status_code == 200
    assert r_reset.json()["active_power_w"] == 0.0

    # Scenario 1: After Proposed
    r_s1 = client.post("/api/v1/demo/scenario/1", json={"mode": "proposed"})
    assert r_s1.status_code == 200
    s1 = r_s1.json()
    assert set(s1["selected_rules"]) == {"R2", "R3", "R5"}
    assert s1["selected_total_weight"] == 15.0
    assert s1["conflict_rate_pct"] == 0.0
    assert len(s1["dispatch_commands"]) == 2

    # Scenario 2: 3,000 W -> 2,300 W (weight 24)
    r_s2 = client.post("/api/v1/demo/scenario/2", json={"mode": "proposed", "power_budget_w": 3000})
    assert r_s2.status_code == 200
    s2 = r_s2.json()
    assert set(s2["selected_rules"]) == {"R1", "R2", "R4"}
    assert s2["active_power_w"] == 2300.0
    assert s2["selected_total_weight"] == 24.0
    assert {q["rule_id"] for q in s2["waiting_queue"]} == {"R3", "R5"}

    # Live Q&A slider -> 2,000 W
    r_qa = client.post("/api/v1/demo/recalculate", json={"power_budget_w": 2000})
    assert r_qa.status_code == 200
    qa = r_qa.json()
    assert set(qa["selected_rules"]) == {"R2", "R3", "R4"}
    assert qa["active_power_w"] == 1600.0
    assert qa["selected_total_weight"] == 21.0

    # Reset back to 3,000 W Scenario 2, fast-forward +5 min x 2, then release AC
    client.post("/api/v1/demo/scenario/2", json={"mode": "proposed", "power_budget_w": 3000})
    ff1 = client.post("/api/v1/demo/fast_forward", json={"minutes": 5}).json()
    ff2 = client.post("/api/v1/demo/fast_forward", json={"minutes": 5}).json()
    assert ff2["virtual_elapsed_min"] == 10
    w5_1 = next(q["current_weight"] for q in ff1["waiting_queue"] if q["rule_id"] == "R5")
    w5_2 = next(q["current_weight"] for q in ff2["waiting_queue"] if q["rule_id"] == "R5")
    assert w5_2 > w5_1

    rel = client.post("/api/v1/demo/release_ac", json={"device": "AC"}).json()
    assert rel["active_power_w"] == 2800.0
    assert rel["waiting_queue"] == []


def test_api_new_scenarios_five_modes_and_presenter():
    client = TestClient(app)

    # All 5 modes supported on Scenario 2 + method_comparison returned
    for m in ("fcfs", "static_priority", "greedy_ratio", "static_ilp", "proposed"):
        resp = client.post("/api/v1/demo/scenario/2", json={"mode": m, "power_budget_w": 3000})
        assert resp.status_code == 200
        body = resp.json()
        assert body["mode"] == m
        assert len(body["method_comparison"]) == 5

    # Scenario 3: semantic conflicts + double AC dedup at 2,000 W
    s3 = client.post("/api/v1/demo/scenario/3", json={"mode": "proposed", "power_budget_w": 2000})
    assert s3.status_code == 200
    d3 = s3.json()
    assert set(d3["selected_rules"]) == {"R1", "R2", "R5"}
    assert d3["active_power_w"] == 1800.0
    assert d3["conflict_rate_pct"] == 0.0
    assert len(d3["method_comparison"]) == 5

    # Scenario 4: 60-min aging vs safety override
    s4 = client.post("/api/v1/demo/scenario/4", json={"mode": "proposed", "power_budget_w": 3000})
    assert s4.status_code == 200
    d4 = s4.json()
    assert "R_SAFE" in d4["selected_rules"]
    assert d4["devices"]["AC"]["state"] == "OFF"
    assert d4["overload"] is False

    # Scenario 5: thrashing cooldown timeline
    s5 = client.post("/api/v1/demo/scenario/5", json={"mode": "proposed", "power_budget_w": 3000})
    assert s5.status_code == 200
    d5 = s5.json()
    tc = d5["thrashing_comparison"]
    assert tc is not None
    assert len(tc["timeline"]) == 6
    assert tc["summary_switches"]["proposed"] < tc["summary_switches"]["static_ilp"]
    assert tc["timeline"][-1]["methods"]["proposed"]["status_tag"] == "SAFE OVERRIDE"

    # Presenter View HTML served cleanly
    pres = client.get("/ui/presenter")
    assert pres.status_code == 200
    assert "Presenter View" in pres.text


def test_dashboard_offline_no_external_cdns():
    url_re = re.compile(r"https?://", re.IGNORECASE)
    for target_dir in (PROJECT_ROOT / "dashboard" / "static", PROJECT_ROOT / "docs"):
        if not target_dir.exists():
            continue
        for path in target_dir.rglob("*"):
            if path.is_file() and path.suffix in {".html", ".css", ".js"}:
                # Skip third-party vendored license comments in vendor/
                if "vendor" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                matches = url_re.findall(text)
                assert not matches, f"Found external URL in {path}: {matches}"

    docs_dir = PROJECT_ROOT / "docs"
    if docs_dir.exists():
        for rel in (
            ".nojekyll",
            "index.html",
            "presenter.html",
            "styles.css",
            "app.js",
            "static_engine.js",
            "presentation_deck.js",
            "data/benchmark_summary.json",
            "figures/baseline_metrics_comparison.svg",
            "vendor/chart.umd.min.js",
            "vendor/cytoscape.min.js",
        ):
            assert (docs_dir / rel).exists(), f"Missing GitHub Pages artifact: docs/{rel}"


def test_static_ui_routes_subpath_safe():
    client = TestClient(app)
    for route in (
        "/ui/",
        "/ui/presenter",
        "/ui/presenter.html",
        "/ui/styles.css",
        "/ui/app.js",
        "/ui/static_engine.js",
        "/ui/presentation_deck.js",
        "/ui/figures/baseline_metrics_comparison.svg",
        "/ui/data/benchmark_summary.json",
    ):
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} returned {resp.status_code}"


def test_static_js_engine_matches_python_coordinator():
    js_script = r"""
const E = require('./dashboard/static/static_engine.js');
const s = new E.StaticDemoSession();
const out = {};

out.s1_fcfs = s.runScenario('1', { mode: 'fcfs', power_budget_w: 3000 });
out.s1_prop = s.runScenario('1', { mode: 'proposed', power_budget_w: 3000 });
out.s2_fcfs = s.runScenario('2', { mode: 'fcfs', power_budget_w: 3000 });
out.s2_greedy = s.runScenario('2', { mode: 'greedy_ratio', power_budget_w: 3000 });
out.s2_prop_3000 = s.runScenario('2', { mode: 'proposed', power_budget_w: 3000 });
out.s2_prop_2000 = s.runScenario('2', { mode: 'proposed', power_budget_w: 2000 });
out.s3_prop = s.runScenario('3', { mode: 'proposed', power_budget_w: 2000 });

// Act 4A: Scenario 2 -> +10m -> Release AC
s.runScenario('2', { mode: 'proposed', power_budget_w: 3000 });
out.act4a_ff1 = s.fastForward(5);
out.act4a_ff2 = s.fastForward(5);
out.act4a_rel = s.releaseDevice('AC');

// Scenario 4B & Scenario 5
out.s4_prop = s.runScenario('4', { mode: 'proposed', power_budget_w: 3000 });
out.s5_prop = s.runScenario('5', { mode: 'proposed', power_budget_w: 3000 });

console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "-e", js_script],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    js_out = json.loads(proc.stdout)

    # Compare exact numerical parity against live Python DemoSession
    client = TestClient(app)

    def py_sc(sid, mode, budget):
        return client.post(f"/api/v1/demo/scenario/{sid}", json={"mode": mode, "power_budget_w": budget}).json()

    pairs = [
        (js_out["s1_fcfs"], py_sc("1", "fcfs", 3000)),
        (js_out["s1_prop"], py_sc("1", "proposed", 3000)),
        (js_out["s2_fcfs"], py_sc("2", "fcfs", 3000)),
        (js_out["s2_greedy"], py_sc("2", "greedy_ratio", 3000)),
        (js_out["s2_prop_3000"], py_sc("2", "proposed", 3000)),
        (js_out["s2_prop_2000"], py_sc("2", "proposed", 2000)),
        (js_out["s3_prop"], py_sc("3", "proposed", 2000)),
        (js_out["s4_prop"], py_sc("4", "proposed", 3000)),
        (js_out["s5_prop"], py_sc("5", "proposed", 3000)),
    ]
    for j, p in pairs:
        assert set(j["selected_rules"]) == set(p["selected_rules"]), f"{j['selected_rules']} != {p['selected_rules']}"
        assert abs(j["active_power_w"] - p["active_power_w"]) < 1e-3
        assert abs(j["selected_total_weight"] - p["selected_total_weight"]) < 1e-2
        assert j["overload"] == p["overload"]
        assert j["conflict_count"] == p["conflict_count"]
        assert j["dispatched_http_count"] == p["dispatched_http_count"]
        assert len(j["method_comparison"]) == len(p["method_comparison"])
        j_desc = {n["rule_id"]: n.get("description", "") for n in j["graph_nodes"]}
        p_desc = {n["rule_id"]: n.get("description", "") for n in p["graph_nodes"]}
        assert j_desc == p_desc
        assert all(bool(v) for v in j_desc.values()), f"Empty rule description in {j_desc}"

    # Check Act 4A aging + AC release parity
    py_sc("2", "proposed", 3000)
    py_ff1 = client.post("/api/v1/demo/fast_forward", json={"minutes": 5}).json()
    py_ff2 = client.post("/api/v1/demo/fast_forward", json={"minutes": 5}).json()
    py_rel = client.post("/api/v1/demo/release_ac", json={"device": "AC"}).json()

    assert js_out["act4a_ff1"]["selected_total_weight"] == py_ff1["selected_total_weight"]
    assert js_out["act4a_ff2"]["waiting_queue"][0]["aging_factor"] == py_ff2["waiting_queue"][0]["aging_factor"]
    assert js_out["act4a_rel"]["active_power_w"] == py_rel["active_power_w"] == 2800.0
    assert set(js_out["act4a_rel"]["selected_rules"]) == set(py_rel["selected_rules"]) == {"R3", "R5"}

    # Check Scenario 5 thrashing timeline parity
    assert (
        js_out["s5_prop"]["thrashing_comparison"]["summary_switches"]
        == pairs[-1][1]["thrashing_comparison"]["summary_switches"]
    )


def test_api_manual_device_toggle_rules_and_js_parity():
    client = TestClient(app)

    # 1. Reset -> turn AC (1500), Ventilation (500), Lamp (300) ON = 2,300 W
    client.post("/api/v1/demo/reset")
    for dev in ("AC", "Ventilation", "Lamp"):
        r = client.post("/api/v1/demo/toggle_device", json={"device": dev}).json()
        assert r["devices"][dev]["state"] == "ON"
        assert r["manual_feedback"]["level"] == "ok"
    assert r["active_power_w"] == 2300.0
    assert r["overload"] is False

    # 2. Try Dehumidifier (800 W -> 3,100 > 3,000 W) in Proposed -> queued, no overload
    r_q = client.post("/api/v1/demo/toggle_device", json={"device": "Dehumidifier"}).json()
    assert r_q["devices"]["Dehumidifier"]["state"] == "OFF"
    assert r_q["active_power_w"] == 2300.0
    assert r_q["overload"] is False
    assert r_q["manual_feedback"]["level"] == "queued"
    assert {q["rule_id"] for q in r_q["waiting_queue"]} == {"R_MAN_DEHUMIDIFIER"}

    # 3. Semantic conflict: AC is ON -> Window OPEN blocked with semantic edge
    r_win = client.post("/api/v1/demo/toggle_device", json={"device": "Window"}).json()
    assert r_win["devices"]["Window"]["state"] == "CLOSE"
    assert r_win["manual_feedback"]["level"] == "conflict"
    assert any(e["conflict_type"] == "semantic" for e in r_win["graph_edges"])

    # 4. Turn AC OFF -> frees 1,500 W -> Dehumidifier auto-wakes (500 + 300 + 800 = 1,600 W)
    r_rel = client.post("/api/v1/demo/toggle_device", json={"device": "AC"}).json()
    assert r_rel["devices"]["AC"]["state"] == "OFF"
    assert r_rel["devices"]["Dehumidifier"]["state"] == "ON"
    assert r_rel["active_power_w"] == 1600.0
    assert r_rel["waiting_queue"] == []
    assert r_rel["manual_feedback"]["level"] == "ok"

    # 5. Switch to FCFS -> forcing overload (> 3,000 W) is allowed and flagged
    client.post("/api/v1/demo/recalculate", json={"mode": "fcfs"})
    r_ov = client.post("/api/v1/demo/toggle_device", json={"device": "AC"}).json()
    assert r_ov["devices"]["AC"]["state"] == "ON"
    assert r_ov["active_power_w"] == 3100.0
    assert r_ov["overload"] is True
    assert r_ov["manual_feedback"]["level"] == "overload"

    # 6. Exact JS parity via node
    js_script = r"""
const E = require('./dashboard/static/static_engine.js');
const s = new E.StaticDemoSession();
s.reset();
s.toggleDevice('AC');
s.toggleDevice('Ventilation');
s.toggleDevice('Lamp');
const q = s.toggleDevice('Dehumidifier');
const win = s.toggleDevice('Window');
const rel = s.toggleDevice('AC');
s.recalculate({ mode: 'fcfs' });
const ov = s.toggleDevice('AC');
console.log(JSON.stringify({ q, win, rel, ov }));
"""
    proc = subprocess.run(
        ["node", "-e", js_script],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    js_out = json.loads(proc.stdout)
    assert js_out["q"]["devices"]["Dehumidifier"]["state"] == "OFF"
    assert js_out["q"]["manual_feedback"]["level"] == "queued"
    assert js_out["q"]["active_power_w"] == r_q["active_power_w"] == 2300.0
    assert js_out["win"]["devices"]["Window"]["state"] == "CLOSE"
    assert js_out["win"]["manual_feedback"]["level"] == "conflict"
    assert any(e["conflict_type"] == "semantic" for e in js_out["win"]["graph_edges"])
    assert js_out["rel"]["devices"]["Dehumidifier"]["state"] == "ON"
    assert js_out["rel"]["active_power_w"] == r_rel["active_power_w"] == 1600.0
    assert js_out["rel"]["waiting_queue"] == []
    assert js_out["ov"]["overload"] is True
    assert js_out["ov"]["active_power_w"] == 3100.0


def test_manual_toggle_on_top_of_scenarios_and_js_parity():
    client = TestClient(app)

    # 1. Scenario 1: manual AC ON blocked by safety rule R3
    client.post("/api/v1/demo/scenario/1", json={"mode": "proposed", "power_budget_w": 3000})
    s1_ac = client.post("/api/v1/demo/toggle_device", json={"device": "AC"}).json()
    assert s1_ac["active_scenario"] == "1"
    assert s1_ac["devices"]["AC"]["state"] == "OFF"
    assert s1_ac["manual_feedback"]["level"] == "conflict"
    assert "R3" in s1_ac["manual_feedback"]["message"]
    s1_ids = {n["rule_id"] for n in s1_ac["graph_nodes"]}
    assert {"R1", "R2", "R3", "R4", "R5", "R_MAN_AC"}.issubset(s1_ids)
    assert any(
        {e["source"], e["target"]} == {"R3", "R_MAN_AC"} and e["conflict_type"] == "direct"
        for e in s1_ac["graph_edges"]
    )

    # 2. Scenario 2: manual Dehumidifier ON queued without duplicating R3; AC OFF wakes {R3, R5}; Window OPEN blocked
    client.post("/api/v1/demo/scenario/2", json={"mode": "proposed", "power_budget_w": 3000})
    s2_d = client.post("/api/v1/demo/toggle_device", json={"device": "Dehumidifier"}).json()
    assert s2_d["devices"]["Dehumidifier"]["state"] == "OFF"
    assert s2_d["manual_feedback"]["level"] == "queued"
    assert {q["rule_id"] for q in s2_d["waiting_queue"]} == {"R3", "R5"}
    assert {"R1", "R2", "R3", "R4", "R5", "R_MAN_DEHUMIDIFIER"}.issubset(
        {n["rule_id"] for n in s2_d["graph_nodes"]}
    )

    s2_rel = client.post("/api/v1/demo/toggle_device", json={"device": "AC"}).json()
    assert s2_rel["devices"]["AC"]["state"] == "OFF"
    assert s2_rel["devices"]["Dehumidifier"]["state"] == "ON"
    assert s2_rel["devices"]["WaterHeater"]["state"] == "ON"
    assert s2_rel["active_power_w"] == 2800.0
    assert s2_rel["waiting_queue"] == []
    s2_status = {n["rule_id"]: n["status"] for n in s2_rel["graph_nodes"]}
    assert s2_status["R_MAN_AC"] == "selected"
    assert s2_status["R1"] == "conflict"

    # Dehumidifier is ON -> Window OPEN blocked by semantic conflict
    s2_win = client.post("/api/v1/demo/toggle_device", json={"device": "Window"}).json()
    assert s2_win["devices"]["Window"]["state"] == "CLOSE"
    assert s2_win["manual_feedback"]["level"] == "conflict"
    assert any(e["conflict_type"] == "semantic" for e in s2_win["graph_edges"])

    # 3. Scenario 3: Window blocked while AC ON -> AC OFF -> Window OPEN succeeds
    client.post("/api/v1/demo/scenario/3", json={"mode": "proposed", "power_budget_w": 2000})
    s3_win_blk = client.post("/api/v1/demo/toggle_device", json={"device": "Window"}).json()
    assert s3_win_blk["devices"]["Window"]["state"] == "CLOSE"
    assert s3_win_blk["manual_feedback"]["level"] == "conflict"
    assert any(e["conflict_type"] == "semantic" for e in s3_win_blk["graph_edges"])

    client.post("/api/v1/demo/toggle_device", json={"device": "AC"})
    s3_win_ok = client.post("/api/v1/demo/toggle_device", json={"device": "Window"}).json()
    assert s3_win_ok["devices"]["Window"]["state"] == "OPEN"
    assert s3_win_ok["active_power_w"] == 300.0
    assert s3_win_ok["manual_feedback"]["level"] == "ok"

    # 4. Scenario 4: manual AC ON blocked by safety rule R_SAFE
    client.post("/api/v1/demo/scenario/4", json={"mode": "proposed", "power_budget_w": 3000})
    s4_ac = client.post("/api/v1/demo/toggle_device", json={"device": "AC"}).json()
    assert s4_ac["devices"]["AC"]["state"] == "OFF"
    assert s4_ac["manual_feedback"]["level"] == "conflict"
    assert "R_SAFE" in s4_ac["manual_feedback"]["message"]

    # 5. JS parity via node
    js_script = r"""
const E = require('./dashboard/static/static_engine.js');
const s = new E.StaticDemoSession();
s.runScenario('1', { mode: 'proposed', power_budget_w: 3000 });
const s1_ac = s.toggleDevice('AC');
s.runScenario('2', { mode: 'proposed', power_budget_w: 3000 });
const s2_d = s.toggleDevice('Dehumidifier');
const s2_rel = s.toggleDevice('AC');
const s2_win = s.toggleDevice('Window');
s.runScenario('3', { mode: 'proposed', power_budget_w: 2000 });
const s3_win_blk = s.toggleDevice('Window');
s.toggleDevice('AC');
const s3_win_ok = s.toggleDevice('Window');
s.runScenario('4', { mode: 'proposed', power_budget_w: 3000 });
const s4_ac = s.toggleDevice('AC');
console.log(JSON.stringify({ s1_ac, s2_d, s2_rel, s2_win, s3_win_blk, s3_win_ok, s4_ac }));
"""
    proc = subprocess.run(
        ["node", "-e", js_script],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    j = json.loads(proc.stdout)
    assert j["s1_ac"]["devices"]["AC"]["state"] == "OFF"
    assert j["s1_ac"]["manual_feedback"]["level"] == "conflict"
    assert "R3" in j["s1_ac"]["manual_feedback"]["message"]
    assert {q["rule_id"] for q in j["s2_d"]["waiting_queue"]} == {"R3", "R5"}
    assert j["s2_rel"]["active_power_w"] == 2800.0
    assert j["s2_rel"]["waiting_queue"] == []
    assert j["s2_win"]["devices"]["Window"]["state"] == "CLOSE"
    assert j["s2_win"]["manual_feedback"]["level"] == "conflict"
    assert j["s3_win_blk"]["devices"]["Window"]["state"] == "CLOSE"
    assert j["s3_win_ok"]["devices"]["Window"]["state"] == "OPEN"
    assert j["s3_win_ok"]["active_power_w"] == 300.0
    assert j["s4_ac"]["devices"]["AC"]["state"] == "OFF"
    assert "R_SAFE" in j["s4_ac"]["manual_feedback"]["message"]


def test_om2m_integration_no_third_party_jars_or_imports():
    om2m_dir = PROJECT_ROOT / "om2m_integration"
    if not om2m_dir.exists():
        return
    jars = list(om2m_dir.rglob("*.jar"))
    assert not jars, f"Third-party JARs are forbidden in om2m_integration/: {jars}"
    for java_file in om2m_dir.rglob("*.java"):
        text = java_file.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("import "):
                pkg = stripped.removeprefix("import ").rstrip(";").strip()
                assert pkg.startswith("java."), f"Non-JDK import forbidden in {java_file}: {line}"
