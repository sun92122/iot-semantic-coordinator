"""Integration tests for OM2M config, bootstrap CLI, webhook bridge, and sensor simulator."""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any, Optional
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

import coordinator.api as api_mod
import coordinator.om2m_bridge as bridge_mod
from coordinator.om2m_config import OM2MConfig, load_om2m_config
from scripts.om2m_bootstrap import check_cli, init_cli, init_om2m_resources
from scripts.om2m_sensor_sim import push_sensor_readings, sim_cli


class _FakeHttpResponse:
    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status = status
        self._raw = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class MockOm2mStore:
    """In-memory mock supporting IN-CSE (:8080) and MN-CSE (:8282) oneM2M semantics."""

    def __init__(self) -> None:
        self.resources: dict[str, dict[str, Any]] = {
            "http://localhost:8080/~/in-cse/in-name": {"ty": 5, "rn": "in-name"},
            "http://localhost:8282/~/mn-cse/mn-name": {"ty": 5, "rn": "mn-name"},
            "http://localhost:8080/~/in-cse/in-name/mn-cse": {"ty": 16, "rn": "mn-cse"},
        }
        self.cins: dict[str, list[dict[str, Any]]] = {}
        self.requests: list[tuple[str, str, Optional[str], Optional[dict[str, Any]]]] = []

    def urlopen(self, req: Any, timeout: float = 1.5) -> _FakeHttpResponse:
        url = req.full_url.rstrip("/")
        method = req.get_method().upper()
        ctype = req.get_header("Content-type") or req.get_header("Content-Type")
        raw_data = req.data.decode("utf-8") if req.data else None
        parsed_body = json.loads(raw_data) if raw_data else None
        self.requests.append((method, url, ctype, parsed_body))

        if method == "GET":
            if url.endswith("/la"):
                container_url = url[:-3]
                items = self.cins.get(container_url, [])
                if not items:
                    raise urllib.error.HTTPError(
                        url, 404, "Not Found", None, io.BytesIO(b"no cin")
                    )
                return _FakeHttpResponse(200, {"m2m:cin": items[-1]})
            if url in self.resources:
                return _FakeHttpResponse(200, self.resources[url])
            raise urllib.error.HTTPError(
                url, 404, "Not Found", None, io.BytesIO(b"not found")
            )

        if method == "POST" and parsed_body is not None:
            if "m2m:ae" in parsed_body:
                rn = parsed_body["m2m:ae"]["rn"]
                target = f"{url}/{rn}"
                if target in self.resources:
                    raise urllib.error.HTTPError(
                        url, 409, "Conflict", None, io.BytesIO(b"exists")
                    )
                self.resources[target] = parsed_body["m2m:ae"]
                return _FakeHttpResponse(201, parsed_body)

            if "m2m:cnt" in parsed_body:
                rn = parsed_body["m2m:cnt"]["rn"]
                target = f"{url}/{rn}"
                if target in self.resources:
                    raise urllib.error.HTTPError(
                        url, 409, "Conflict", None, io.BytesIO(b"exists")
                    )
                self.resources[target] = parsed_body["m2m:cnt"]
                return _FakeHttpResponse(201, parsed_body)

            if "m2m:sub" in parsed_body:
                rn = parsed_body["m2m:sub"]["rn"]
                target = f"{url}/{rn}"
                if target in self.resources:
                    raise urllib.error.HTTPError(
                        url, 409, "Conflict", None, io.BytesIO(b"exists")
                    )
                self.resources[target] = parsed_body["m2m:sub"]
                return _FakeHttpResponse(201, parsed_body)

            if "m2m:cin" in parsed_body:
                self.cins.setdefault(url, []).append(parsed_body["m2m:cin"])
                return _FakeHttpResponse(201, parsed_body)

        parsed_u = urlparse(url)
        raise urllib.error.HTTPError(
            url, 400, f"Unsupported mock request {method} {parsed_u.path}", None, io.BytesIO(b"bad")
        )


@pytest.fixture
def mock_om2m(monkeypatch: pytest.MonkeyPatch) -> MockOm2mStore:
    store = MockOm2mStore()
    monkeypatch.setattr(bridge_mod.urllib.request, "urlopen", store.urlopen)
    return store


def test_om2m_config_defaults_and_env_overrides(tmp_path, monkeypatch: pytest.MonkeyPatch):
    for var in (
        "OM2M_IN_URL",
        "OM2M_MN_URL",
        "OM2M_ORIGIN",
        "OM2M_ACTUATOR_TARGET_CSE",
        "OM2M_POWER_BUDGET_W",
    ):
        monkeypatch.delenv(var, raising=False)

    defaults = load_om2m_config(env_path=tmp_path / "nonexistent.env")
    assert defaults.in_cse_url == "http://localhost:8080"
    assert defaults.mn_cse_url == "http://localhost:8282"
    assert defaults.in_cse_id == "in-cse"
    assert defaults.in_cse_name == "in-name"
    assert defaults.mn_cse_id == "mn-cse"
    assert defaults.mn_cse_name == "mn-name"
    assert defaults.origin == "admin:admin"
    assert defaults.actuator_data_url("AC") == "http://localhost:8080/~/in-cse/in-name/Actuators/AC/DATA"
    assert defaults.sensor_data_url("Temperature") == "http://localhost:8282/~/mn-cse/mn-name/Sensors/Temperature/DATA"

    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "\n".join(
            [
                "OM2M_IN_URL=http://10.0.0.1:8080",
                "OM2M_ORIGIN=ae_user:secret",
                "OM2M_ACTUATOR_TARGET_CSE=mn",
                "OM2M_POWER_BUDGET_W=2500",
            ]
        ),
        encoding="utf-8",
    )
    # Process env overrides .env
    monkeypatch.setenv("OM2M_IN_URL", "http://10.0.0.99:9080")
    cfg = load_om2m_config(env_path=dotenv)
    assert cfg.in_cse_url == "http://10.0.0.99:9080"
    assert cfg.origin == "ae_user:secret"
    assert cfg.actuator_target_cse == "mn"
    assert cfg.power_budget_w == 2500.0
    assert cfg.actuator_data_url("Lamp") == "http://localhost:8282/~/mn-cse/mn-name/Actuators/Lamp/DATA"


def test_om2m_bootstrap_init_idempotent_and_dry_run(mock_om2m: MockOm2mStore):
    cfg = OM2MConfig()

    # Dry-run sends zero HTTP requests
    dry = init_om2m_resources(cfg, with_subscriptions=True, dry_run=True)
    assert dry["ok"] is True
    assert dry["counts"]["DRY_RUN"] > 0
    assert len(mock_om2m.requests) == 0

    # First live run creates all Sensors, Actuators, initial CINs, and SUBs
    first = init_om2m_resources(cfg, with_subscriptions=True, dry_run=False)
    assert first["ok"] is True
    assert first["counts"]["CREATED"] > 0
    assert first["counts"]["ERROR"] == 0
    assert "http://localhost:8282/~/mn-cse/mn-name/Sensors/Temperature/DATA/SubCoordinator" in mock_om2m.resources
    assert "http://localhost:8080/~/in-cse/in-name/Actuators/AC/DATA" in mock_om2m.resources

    # Second live run gets 409 Conflict on existing resources and still succeeds cleanly
    second = init_om2m_resources(cfg, with_subscriptions=True, dry_run=False)
    assert second["ok"] is True
    assert second["counts"]["CREATED"] == 0
    assert second["counts"]["EXISTS"] == first["counts"]["CREATED"]
    assert second["counts"]["ERROR"] == 0


def test_om2m_check_connectivity_and_remote_cse(mock_om2m: MockOm2mStore, capsys: pytest.CaptureFixture[str]):
    # Before init -> not ready (missing Sensors/Actuators AEs)
    assert check_cli(["--json"]) == 1
    before = json.loads(capsys.readouterr().out)
    assert before["in_cse"]["ok"] is True
    assert before["mn_cse"]["ok"] is True
    assert before["mn_registered_in_in"]["ok"] is True
    assert before["sensors_ae"]["ok"] is False
    assert before["ready"] is False

    # Init then check -> READY
    assert init_cli([]) == 0
    capsys.readouterr()
    assert check_cli(["--json"]) == 0
    after = json.loads(capsys.readouterr().out)
    assert after["ready"] is True
    assert after["sensors_ae"]["ok"] is True
    assert after["actuators_ae"]["ok"] is True


def test_om2m_notify_vrq_handshake_and_sensor_coordination(mock_om2m: MockOm2mStore):
    # Initialize resource tree and reset bridge/engine state cleanly
    init_om2m_resources(api_mod.om2m_config)
    api_mod.api_engine.reset()
    api_mod.om2m_bridge.sensor_values.clear()
    api_mod.om2m_bridge.device_states["AC"].state = "ON"
    api_mod.om2m_bridge.device_states["Lamp"].state = "OFF"
    mock_om2m.cins.clear()

    client = TestClient(api_mod.app)

    # 1. oneM2M Subscription verification handshake (vrq: true)
    vrq_resp = client.post(
        "/api/v1/om2m/notify",
        json={"m2m:sgn": {"vrq": True, "sur": "/mn-cse/mn-name/Sensors/Temperature/DATA/SubCoordinator"}},
    )
    assert vrq_resp.status_code == 200
    assert vrq_resp.json() == {"status": "verified", "vrq": True}

    # 2. High temperature (32°C) -> AC already ON, so no-op suppressed
    r_temp = client.post(
        "/api/v1/om2m/notify",
        json={
            "m2m:sgn": {
                "sur": "/mn-cse/mn-name/Sensors/Temperature/DATA/SubCoordinator",
                "nev": {"rep": {"m2m:cin": {"con": '{"sensor":"Temperature","value":32.0}'}}},
            }
        },
    ).json()
    assert r_temp["status"] == "coordinated"
    assert "R1" in r_temp["triggered_rules"]
    assert r_temp["dispatched"] == []  # AC was already ON

    # 3. Sudden power overload (3,400 W > 3,000 W) -> Safety rule R3 turns AC OFF & dispatches CIN
    r_pwr = client.post(
        "/api/v1/om2m/notify",
        json={
            "m2m:sgn": {
                "sur": "/mn-cse/mn-name/Sensors/TotalPower/DATA/SubCoordinator",
                "nev": {"rep": {"m2m:cin": {"con": "3400"}}},
            }
        },
    ).json()
    assert "R3" in r_pwr["coordination"]["selected_rules"]
    assert "R1" in r_pwr["coordination"]["rejected_by_conflict"]
    assert len(r_pwr["dispatched"]) == 1
    assert r_pwr["dispatched"][0]["device"] == "AC"
    assert r_pwr["dispatched"][0]["action"] == "OFF"
    assert r_pwr["dispatched"][0]["status_code"] == 201
    assert len(mock_om2m.cins["http://localhost:8080/~/in-cse/in-name/Actuators/AC/DATA"]) == 1

    # 4. Duplicate overload notification -> no-op suppressed (zero extra POSTs)
    r_dup = client.post(
        "/api/v1/om2m/notify",
        json={
            "m2m:sgn": {
                "sur": "/mn-cse/mn-name/Sensors/TotalPower/DATA/SubCoordinator",
                "nev": {"rep": {"m2m:cin": {"con": "3450"}}},
            }
        },
    ).json()
    assert r_dup["dispatched"] == []
    assert len(mock_om2m.cins["http://localhost:8080/~/in-cse/in-name/Actuators/AC/DATA"]) == 1


def test_om2m_sync_states_and_runtime_config_endpoints(mock_om2m: MockOm2mStore):
    orig_cfg = api_mod.om2m_config.model_dump()
    try:
        # Seed latest CINs on IN-CSE mock store
        mock_om2m.cins["http://localhost:8080/~/in-cse/in-name/Actuators/AC/DATA"] = [
            {"con": '{"device":"AC","action":"ON","ts":100}'}
        ]
        mock_om2m.cins["http://localhost:8080/~/in-cse/in-name/Actuators/Lamp/DATA"] = [
            {"con": "ON"}
        ]
        client = TestClient(api_mod.app)

        sync_resp = client.post("/api/v1/om2m/sync_states")
        assert sync_resp.status_code == 200
        sync_body = sync_resp.json()
        assert sync_body["synced_count"] == 2
        assert sync_body["devices"]["AC"]["state"] == "ON"
        assert sync_body["devices"]["Lamp"]["state"] == "ON"

        # Runtime config update
        upd = client.post(
            "/api/v1/om2m/config",
            json={"power_budget_w": 2400.0, "actuator_target_cse": "mn"},
        )
        assert upd.status_code == 200
        assert upd.json()["config"]["power_budget_w"] == 2400.0
        assert upd.json()["config"]["actuator_target_cse"] == "mn"

        status = client.get("/api/v1/om2m/status?probe=true")
        assert status.status_code == 200
        st_body = status.json()
        assert st_body["config"]["power_budget_w"] == 2400.0
        assert st_body["connectivity"]["in_cse"]["ok"] is True
        assert st_body["connectivity"]["mn_cse"]["ok"] is True
    finally:
        # Restore original config so other tests stay isolated
        for k, v in orig_cfg.items():
            setattr(api_mod.om2m_config, k, v)


def test_om2m_sensor_sim_push_and_dry_run(mock_om2m: MockOm2mStore):
    cfg = OM2MConfig()
    dry = push_sensor_readings(cfg, {"Temperature": 33.0}, cse="mn", dry_run=True)
    assert len(dry) == 1 and dry[0]["status"] == "DRY_RUN"
    assert len(mock_om2m.requests) == 0

    assert sim_cli(["--scenario", "1", "--cse", "mn"]) == 0
    assert "http://localhost:8282/~/mn-cse/mn-name/Sensors/Temperature/DATA" in mock_om2m.cins
    assert "http://localhost:8282/~/mn-cse/mn-name/Sensors/TotalPower/DATA" in mock_om2m.cins
