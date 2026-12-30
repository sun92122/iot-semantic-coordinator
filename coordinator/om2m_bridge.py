"""oneM2M HTTP helpers, CSE probe, and Subscription Webhook Bridge for Eclipse OM2M.

Pure Python standard library HTTP client (zero extra dependencies) keeping the
Single Source of Truth in CoordinationEngine (KCG-ILP).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from coordinator.models import (
    DEFAULT_DEVICE_POWERS,
    CoordinationRequest,
    DeviceState,
    DispatchCommand,
    Rule,
)
from coordinator.om2m_config import OM2MConfig
from coordinator.queue_manager import CoordinationEngine

DEFAULT_SENSORS: tuple[str, ...] = (
    "Temperature",
    "Humidity",
    "Occupancy",
    "Illuminance",
    "CO2",
    "TotalPower",
    "WaterTemperature",
)

DEFAULT_ACTUATORS: dict[str, str] = {
    "AC": "OFF",
    "Ventilation": "OFF",
    "Dehumidifier": "OFF",
    "Lamp": "OFF",
    "WaterHeater": "OFF",
    "Window": "CLOSE",
    "Heater": "OFF",
}

_SENSOR_LOOKUP: dict[str, str] = {name.lower(): name for name in DEFAULT_SENSORS}
_VALID_ACTIONS: set[str] = {"ON", "OFF", "OPEN", "CLOSE"}


def om2m_get(
    url: str,
    origin: str,
    timeout: float = 1.5,
) -> tuple[Optional[int], Optional[dict[str, Any]], Optional[str]]:
    """Perform a JSON GET against an Eclipse OM2M CSE endpoint."""
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/json",
            "X-M2M-Origin": origin,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            raw = resp.read().decode("utf-8", errors="replace").strip()
            parsed: Optional[dict[str, Any]] = None
            if raw:
                try:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        parsed = data
                except json.JSONDecodeError:
                    parsed = None
            return status, parsed, None
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace").strip()
        except Exception:
            body = ""
        return int(exc.code), None, body or f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, None, f"{type(exc).__name__}: {exc}"


def om2m_post(
    url: str,
    origin: str,
    ty: int,
    payload: dict[str, Any],
    timeout: float = 1.5,
) -> tuple[Optional[int], Optional[dict[str, Any]], Optional[str]]:
    """Perform a oneM2M resource-creation POST (ty=2 AE, 3 CNT, 4 CIN, 23 SUB)."""
    data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data_bytes,
        method="POST",
        headers={
            "Content-Type": f"application/json;ty={ty}",
            "Accept": "application/json",
            "X-M2M-Origin": origin,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            raw = resp.read().decode("utf-8", errors="replace").strip()
            parsed: Optional[dict[str, Any]] = None
            if raw:
                try:
                    loaded = json.loads(raw)
                    if isinstance(loaded, dict):
                        parsed = loaded
                except json.JSONDecodeError:
                    parsed = None
            return status, parsed, None
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace").strip()
        except Exception:
            body = ""
        return int(exc.code), None, body or f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, None, f"{type(exc).__name__}: {exc}"


def parse_cin_content(con: Any) -> dict[str, Any]:
    """Parse oneM2M m2m:cin `con` field into a normalized dictionary."""
    if isinstance(con, dict):
        return con
    if isinstance(con, (int, float)):
        return {"value": float(con)}
    if not isinstance(con, str):
        return {}

    text = con.strip()
    if not text:
        return {}

    if text.startswith("{") and text.endswith("}"):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, dict):
                return loaded
        except json.JSONDecodeError:
            pass

    upper = text.upper()
    if upper in _VALID_ACTIONS:
        return {"action": upper}

    try:
        return {"value": float(text)}
    except ValueError:
        return {"raw": text}


def probe_om2m(config: OM2MConfig) -> dict[str, Any]:
    """Read-only probe of IN-CSE, MN-CSE, MN->IN registration, and core AEs."""
    timeout = config.timeout_sec

    in_root = config.cse_root_url("in")
    in_origin = config.effective_origin("in")
    in_status, _, in_err = om2m_get(in_root, in_origin, timeout=timeout)
    in_ok = in_status is not None and 200 <= in_status < 300

    mn_root = config.cse_root_url("mn")
    mn_origin = config.effective_origin("mn")
    mn_status, _, mn_err = om2m_get(mn_root, mn_origin, timeout=timeout)
    mn_ok = mn_status is not None and 200 <= mn_status < 300

    mn_reg_ok = False
    mn_reg_url = config.remote_mn_candidates()[0]
    mn_reg_status: Optional[int] = None
    mn_reg_err: Optional[str] = None
    for cand in config.remote_mn_candidates():
        st, _, err = om2m_get(cand, in_origin, timeout=timeout)
        mn_reg_url = cand
        mn_reg_status = st
        mn_reg_err = err
        if st is not None and 200 <= st < 300:
            mn_reg_ok = True
            mn_reg_err = None
            break

    sensors_url = config.sensors_ae_url("mn")
    s_status, _, s_err = om2m_get(sensors_url, mn_origin, timeout=timeout)
    s_ok = s_status is not None and 200 <= s_status < 300

    act_cse = config.actuator_target_cse
    act_url = config.actuators_ae_url(act_cse)
    act_origin = config.effective_origin(act_cse)
    a_status, _, a_err = om2m_get(act_url, act_origin, timeout=timeout)
    a_ok = a_status is not None and 200 <= a_status < 300

    return {
        "ready": bool(in_ok and mn_ok and s_ok and a_ok),
        "in_cse": {
            "url": in_root,
            "ok": in_ok,
            "status": in_status,
            "error": None if in_ok else in_err,
        },
        "mn_cse": {
            "url": mn_root,
            "ok": mn_ok,
            "status": mn_status,
            "error": None if mn_ok else mn_err,
        },
        "mn_registered_in_in": {
            "url": mn_reg_url,
            "ok": mn_reg_ok,
            "status": mn_reg_status,
            "error": None if mn_reg_ok else mn_reg_err,
        },
        "sensors_ae": {
            "url": sensors_url,
            "cse": "mn",
            "ok": s_ok,
            "status": s_status,
            "error": None if s_ok else s_err,
        },
        "actuators_ae": {
            "url": act_url,
            "cse": act_cse,
            "ok": a_ok,
            "status": a_status,
            "error": None if a_ok else a_err,
        },
    }


def _make_default_device_states(timestamp: int = 0) -> dict[str, DeviceState]:
    return {
        device: DeviceState(
            state=init_state,
            power_w=DEFAULT_DEVICE_POWERS.get(device, 0.0),
            last_switch_ts=timestamp,
        )
        for device, init_state in DEFAULT_ACTUATORS.items()
    }


def _extract_sensor_name(sur: str, parsed_con: dict[str, Any]) -> Optional[str]:
    con_sensor = parsed_con.get("sensor")
    if isinstance(con_sensor, str) and con_sensor.strip().lower() in _SENSOR_LOOKUP:
        return _SENSOR_LOOKUP[con_sensor.strip().lower()]

    if sur:
        for seg in sur.replace("\\", "/").split("/"):
            key = seg.strip().lower()
            if key in _SENSOR_LOOKUP:
                return _SENSOR_LOOKUP[key]
    return None


def _extract_numeric_value(parsed_con: dict[str, Any]) -> Optional[float]:
    for key in ("value", "val", "reading"):
        if key in parsed_con:
            try:
                return float(parsed_con[key])
            except (TypeError, ValueError):
                pass
    return None


class OM2MBridge:
    """Bridges live Eclipse OM2M oneM2M notifications into CoordinationEngine."""

    def __init__(self, config: OM2MConfig, engine: CoordinationEngine) -> None:
        self.config = config
        self.engine = engine
        self.device_states: dict[str, DeviceState] = _make_default_device_states()
        self.sensor_values: dict[str, float] = {}
        self.last_notification: Optional[dict[str, Any]] = None
        self.recent_dispatches: list[dict[str, Any]] = []

    def sync_device_states_from_cse(self) -> dict[str, Any]:
        """Pull latest actuator CIN (/la) from the configured OM2M CSE."""
        cse = self.config.actuator_target_cse
        origin = self.config.effective_origin(cse)
        synced = 0
        errors: dict[str, str] = {}
        devices_out: dict[str, dict[str, Any]] = {}

        for device in DEFAULT_ACTUATORS:
            url = self.config.actuator_latest_url(device, cse=cse)
            status, body, err = om2m_get(url, origin, timeout=self.config.timeout_sec)
            if status is not None and 200 <= status < 300 and body is not None:
                cin = body.get("m2m:cin", body)
                parsed = parse_cin_content(cin.get("con") if isinstance(cin, dict) else None)
                action_raw = parsed.get("action") or parsed.get("state")
                if isinstance(action_raw, str) and action_raw.strip().upper() in _VALID_ACTIONS:
                    norm_action = action_raw.strip().upper()
                    prev = self.device_states.get(device)
                    if prev is None:
                        self.device_states[device] = DeviceState(
                            state=norm_action,
                            power_w=DEFAULT_DEVICE_POWERS.get(device, 0.0),
                            last_switch_ts=int(time.time()),
                        )
                    else:
                        prev.state = norm_action
                    synced += 1
                    devices_out[device] = {
                        "state": norm_action,
                        "url": url,
                        "status": status,
                    }
                    continue
                errors[device] = f"Unrecognized CIN payload: {parsed}"
            else:
                errors[device] = err or f"HTTP {status}"
            devices_out[device] = {
                "state": self.device_states[device].state if device in self.device_states else "OFF",
                "url": url,
                "status": status,
            }

        return {
            "target_cse": cse,
            "synced_count": synced,
            "total_devices": len(DEFAULT_ACTUATORS),
            "devices": devices_out,
            "errors": errors,
        }

    def evaluate_sensor_rules(self, sensors: dict[str, float]) -> list[Rule]:
        """Map live sensor readings to semantic rules aligned with sample_rules.sparql."""
        rules: list[Rule] = []
        budget = float(self.config.power_budget_w)

        temp = sensors.get("Temperature")
        if temp is not None and temp > 30.0:
            rules.append(
                Rule(
                    rule_id="R1",
                    target_device="AC",
                    action="ON",
                    base_priority=0.65,
                    base_weight=5.0,
                    sensor_value=temp,
                    threshold=30.0,
                    max_deviation=10.0,
                    reference_urgency=0.2,
                    is_safety_critical=False,
                    description="高溫開啟冷氣 (Temperature > 30°C)",
                )
            )

        occ = sensors.get("Occupancy")
        if occ is not None and occ == 0:
            rules.append(
                Rule(
                    rule_id="R2",
                    target_device="AC",
                    action="OFF",
                    base_priority=0.55,
                    base_weight=4.0,
                    sensor_value=0.0,
                    threshold=1.0,
                    max_deviation=1.0,
                    is_boolean_sensor=True,
                    is_safety_critical=False,
                    description="無人自動關閉冷氣 (Occupancy == 0)",
                )
            )

        total_power = sensors.get("TotalPower")
        if total_power is not None and total_power > budget:
            rules.append(
                Rule(
                    rule_id="R3",
                    target_device="AC",
                    action="OFF",
                    base_priority=1.0,
                    base_weight=8.0,
                    sensor_value=total_power,
                    threshold=budget,
                    max_deviation=1000.0,
                    reference_urgency=0.2,
                    is_safety_critical=True,
                    description=f"過載保護關閉冷氣 (TotalPower > {int(budget)} W)",
                )
            )

        hum = sensors.get("Humidity")
        if hum is not None and hum > 70.0:
            rules.append(
                Rule(
                    rule_id="R4",
                    target_device="AC",
                    action="ON",
                    base_priority=0.70,
                    base_weight=7.0,
                    sensor_value=hum,
                    threshold=70.0,
                    max_deviation=30.0,
                    reference_urgency=0.5,
                    is_safety_critical=False,
                    description="高濕度開啟冷氣除濕 (Humidity > 70%)",
                )
            )

        illum = sensors.get("Illuminance")
        if occ is not None and occ >= 1 and illum is not None and illum < 300.0:
            rules.append(
                Rule(
                    rule_id="R5",
                    target_device="Lamp",
                    action="ON",
                    base_priority=0.60,
                    base_weight=3.0,
                    sensor_value=1.0,
                    threshold=0.5,
                    max_deviation=1.0,
                    is_boolean_sensor=True,
                    is_safety_critical=False,
                    description="有人且照度不足開啟照明 (Occupancy >= 1 & Illuminance < 300 lx)",
                )
            )

        co2 = sensors.get("CO2")
        if co2 is not None and co2 > 800.0:
            rules.append(
                Rule(
                    rule_id="R_VENT",
                    target_device="Ventilation",
                    action="ON",
                    base_priority=0.85,
                    base_weight=8.0,
                    sensor_value=co2,
                    threshold=800.0,
                    max_deviation=600.0,
                    reference_urgency=0.5,
                    is_safety_critical=False,
                    description="CO2 超標開啟換氣 (CO2 > 800 ppm)",
                )
            )

        if hum is not None and hum > 65.0:
            rules.append(
                Rule(
                    rule_id="R_DEHUM",
                    target_device="Dehumidifier",
                    action="ON",
                    base_priority=0.65,
                    base_weight=6.0,
                    sensor_value=hum,
                    threshold=65.0,
                    max_deviation=26.0,
                    reference_urgency=0.5,
                    is_safety_critical=False,
                    description="濕度偏高開啟除濕機 (Humidity > 65%)",
                )
            )

        water_temp = sensors.get("WaterTemperature")
        if water_temp is not None and water_temp < 55.0:
            rules.append(
                Rule(
                    rule_id="R_WH",
                    target_device="WaterHeater",
                    action="ON",
                    base_priority=0.35,
                    base_weight=3.0,
                    sensor_value=water_temp,
                    threshold=55.0,
                    max_deviation=20.0,
                    reference_urgency=0.35,
                    is_safety_critical=False,
                    description="水溫過低開啟熱水器 (WaterTemperature < 55°C)",
                )
            )

        return rules

    def handle_notification(
        self,
        payload: dict[str, Any],
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Handle standard oneM2M m2m:sgn notification (including vrq handshake)."""
        sgn = payload.get("m2m:sgn", payload)
        if not isinstance(sgn, dict):
            return {"status": "ignored", "reason": "invalid m2m:sgn payload"}

        # oneM2M Subscription verification handshake
        if sgn.get("vrq") is True:
            return {"status": "verified", "vrq": True}

        if sgn.get("sud") is True:
            return {"status": "deleted", "sud": True}

        sur = str(sgn.get("sur", ""))
        nev = sgn.get("nev") if isinstance(sgn.get("nev"), dict) else {}
        rep = nev.get("rep") if isinstance(nev.get("rep"), dict) else {}
        cin = rep.get("m2m:cin", rep) if isinstance(rep, dict) else {}
        con = cin.get("con") if isinstance(cin, dict) else None

        parsed_con = parse_cin_content(con)
        sensor_name = _extract_sensor_name(sur, parsed_con)
        numeric_val = _extract_numeric_value(parsed_con)

        if sensor_name is None or numeric_val is None:
            return {
                "status": "ignored",
                "reason": "notification does not contain a recognized sensor reading",
                "sur": sur,
                "parsed": parsed_con,
            }

        now_ts = int(time.time())
        self.sensor_values[sensor_name] = numeric_val

        rules = self.evaluate_sensor_rules(self.sensor_values)
        req = CoordinationRequest(
            timestamp=now_ts,
            power_budget_w=self.config.power_budget_w,
            current_device_states={k: v.model_copy() for k, v in self.device_states.items()},
            triggered_rules=rules,
        )
        detail = self.engine.coordinate(req, method="proposed", use_internal_queue=True)
        coord_resp = detail.to_api_response().model_dump()

        # Deduplicate commands by target device and suppress no-op writes
        dedup: dict[str, DispatchCommand] = {}
        for cmd in detail.dispatch_commands:
            dedup[cmd.target_device] = DispatchCommand(
                target_device=cmd.target_device,
                action=cmd.action.strip().upper(),
            )

        target_cse = self.config.actuator_target_cse
        origin = self.config.effective_origin(target_cse)
        dispatched: list[dict[str, Any]] = []

        for device, cmd in dedup.items():
            prev = self.device_states.get(device)
            current_action = prev.normalized_state() if prev is not None else "OFF"
            if current_action == cmd.action:
                continue

            url = self.config.actuator_data_url(device, cse=target_cse)
            cin_body = {
                "m2m:cin": {
                    "cnf": "text/plain:0",
                    "con": json.dumps(
                        {"device": device, "action": cmd.action, "ts": now_ts},
                        separators=(",", ":"),
                    ),
                }
            }
            if dry_run:
                status_code: Optional[int] = None
                err: Optional[str] = None
                dispatch_status = "DRY_RUN"
            else:
                status_code, _, err = om2m_post(
                    url, origin, ty=4, payload=cin_body, timeout=self.config.timeout_sec
                )
                dispatch_status = (
                    f"{status_code} OK"
                    if status_code is not None and 200 <= status_code < 300
                    else f"ERROR ({err or status_code})"
                )

            if prev is None:
                self.device_states[device] = DeviceState(
                    state=cmd.action,
                    power_w=DEFAULT_DEVICE_POWERS.get(device, 0.0),
                    last_switch_ts=now_ts,
                )
            else:
                prev.state = cmd.action
                prev.last_switch_ts = now_ts

            record = {
                "ts": now_ts,
                "device": device,
                "action": cmd.action,
                "url": url,
                "status_code": status_code,
                "status": dispatch_status,
                "error": err,
                "dry_run": dry_run,
            }
            dispatched.append(record)
            self.recent_dispatches.insert(0, record)

        self.recent_dispatches = self.recent_dispatches[:50]

        result = {
            "status": "coordinated",
            "timestamp": now_ts,
            "sensor": sensor_name,
            "value": numeric_val,
            "triggered_rules": [r.rule_id for r in rules],
            "coordination": coord_resp,
            "dispatched": dispatched,
        }
        self.last_notification = {
            "timestamp": now_ts,
            "sensor": sensor_name,
            "value": numeric_val,
            "triggered_rules": [r.rule_id for r in rules],
            "selected_rules": coord_resp["selected_rules"],
            "dispatched_count": len(dispatched),
        }
        return result
