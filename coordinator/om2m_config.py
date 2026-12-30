"""Configurable Eclipse OM2M IN-CSE / MN-CSE connection settings.

Supports defaults matching standard Eclipse OM2M deployments:
- IN-CSE: http://localhost:8080/~/in-cse/in-name
- MN-CSE: http://localhost:8282/~/mn-cse/mn-name
- Origin: admin:admin

Configuration precedence (highest to lowest):
1. Runtime updates via POST /api/v1/om2m/config
2. Process environment variables (OM2M_*)
3. Project root .env file (if present)
4. Built-in Eclipse OM2M defaults
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class OM2MConfigUpdate(BaseModel):
    """Partial update payload for runtime OM2M configuration updates."""

    in_cse_url: Optional[str] = None
    in_cse_id: Optional[str] = None
    in_cse_name: Optional[str] = None
    mn_cse_url: Optional[str] = None
    mn_cse_id: Optional[str] = None
    mn_cse_name: Optional[str] = None
    origin: Optional[str] = None
    in_origin: Optional[str] = None
    mn_origin: Optional[str] = None
    sensors_ae: Optional[str] = None
    actuators_ae: Optional[str] = None
    data_cnt: Optional[str] = None
    actuator_target_cse: Optional[Literal["in", "mn"]] = None
    notify_url: Optional[str] = None
    power_budget_w: Optional[float] = Field(default=None, gt=0)
    timeout_sec: Optional[float] = Field(default=None, gt=0)


class OM2MConfig(BaseModel):
    """Eclipse OM2M IN-CSE and MN-CSE connection and resource tree configuration."""

    in_cse_url: str = "http://localhost:8080"
    in_cse_id: str = "in-cse"
    in_cse_name: str = "in-name"
    mn_cse_url: str = "http://localhost:8282"
    mn_cse_id: str = "mn-cse"
    mn_cse_name: str = "mn-name"
    origin: str = "admin:admin"
    in_origin: Optional[str] = None
    mn_origin: Optional[str] = None
    sensors_ae: str = "Sensors"
    actuators_ae: str = "Actuators"
    data_cnt: str = "DATA"
    actuator_target_cse: Literal["in", "mn"] = "in"
    notify_url: str = "http://localhost:8000/api/v1/om2m/notify"
    power_budget_w: float = Field(default=3000.0, gt=0)
    timeout_sec: float = Field(default=1.5, gt=0)

    def _normalize_cse(self, cse: Optional[str]) -> Literal["in", "mn"]:
        val = (cse or self.actuator_target_cse).strip().lower()
        return "mn" if val == "mn" else "in"

    def effective_origin(self, cse: Optional[str] = None) -> str:
        target = self._normalize_cse(cse)
        if target == "mn" and self.mn_origin:
            return self.mn_origin.strip()
        if target == "in" and self.in_origin:
            return self.in_origin.strip()
        return self.origin.strip()

    def cse_root_url(self, cse: str = "in") -> str:
        target = self._normalize_cse(cse)
        if target == "mn":
            base = self.mn_cse_url.rstrip("/")
            return f"{base}/~/{self.mn_cse_id.strip('/')}/{self.mn_cse_name.strip('/')}"
        base = self.in_cse_url.rstrip("/")
        return f"{base}/~/{self.in_cse_id.strip('/')}/{self.in_cse_name.strip('/')}"

    def remote_mn_candidates(self) -> list[str]:
        """Return possible remoteCSE URLs for MN-CSE registered under IN-CSE."""
        in_root = self.cse_root_url("in")
        candidates: list[str] = []
        for segment in (self.mn_cse_id.strip("/"), self.mn_cse_name.strip("/")):
            if segment:
                url = f"{in_root}/{segment}"
                if url not in candidates:
                    candidates.append(url)
        return candidates

    def sensors_ae_url(self, cse: str = "mn") -> str:
        return f"{self.cse_root_url(cse)}/{self.sensors_ae.strip('/')}"

    def sensor_container_url(self, sensor: str, cse: str = "mn") -> str:
        return f"{self.sensors_ae_url(cse)}/{sensor.strip('/')}"

    def sensor_data_url(self, sensor: str, cse: str = "mn") -> str:
        return f"{self.sensor_container_url(sensor, cse)}/{self.data_cnt.strip('/')}"

    def actuators_ae_url(self, cse: Optional[str] = None) -> str:
        target = self._normalize_cse(cse)
        return f"{self.cse_root_url(target)}/{self.actuators_ae.strip('/')}"

    def actuator_container_url(self, device: str, cse: Optional[str] = None) -> str:
        return f"{self.actuators_ae_url(cse)}/{device.strip('/')}"

    def actuator_data_url(self, device: str, cse: Optional[str] = None) -> str:
        return f"{self.actuator_container_url(device, cse)}/{self.data_cnt.strip('/')}"

    def actuator_latest_url(self, device: str, cse: Optional[str] = None) -> str:
        return f"{self.actuator_data_url(device, cse)}/la"

    def apply_update(self, update: OM2MConfigUpdate) -> "OM2MConfig":
        """Apply non-null partial updates to this configuration in place and return self."""
        data = update.model_dump(exclude_unset=True, exclude_none=True)
        if not data:
            return self
        candidate = self.model_copy(update=data)
        # Re-validate via model_validate so constraints (e.g. gt=0, Literal) are enforced
        validated = OM2MConfig.model_validate(candidate.model_dump())
        for field_name in OM2MConfig.model_fields:
            setattr(self, field_name, getattr(validated, field_name))
        return self


def _parse_dotenv(path: Path) -> dict[str, str]:
    """Minimal stdlib-only .env file parser."""
    parsed: dict[str, str] = {}
    if not path.exists() or not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            parsed[key] = val
    return parsed


def load_om2m_config(env_path: Optional[Path] = None) -> OM2MConfig:
    """Load OM2MConfig from .env (optional) overridden by os.environ."""
    dotenv_file = env_path if env_path is not None else (PROJECT_ROOT / ".env")
    values = _parse_dotenv(dotenv_file)
    # Process environment overrides .env
    for key, val in os.environ.items():
        if key.startswith("OM2M_"):
            values[key] = val

    def _get(name: str) -> Optional[str]:
        raw = values.get(name)
        if raw is None:
            return None
        stripped = raw.strip()
        return stripped if stripped != "" else None

    kwargs: dict[str, object] = {}
    str_map = {
        "OM2M_IN_URL": "in_cse_url",
        "OM2M_IN_CSE_ID": "in_cse_id",
        "OM2M_IN_CSE_NAME": "in_cse_name",
        "OM2M_MN_URL": "mn_cse_url",
        "OM2M_MN_CSE_ID": "mn_cse_id",
        "OM2M_MN_CSE_NAME": "mn_cse_name",
        "OM2M_ORIGIN": "origin",
        "OM2M_IN_ORIGIN": "in_origin",
        "OM2M_MN_ORIGIN": "mn_origin",
        "OM2M_SENSORS_AE": "sensors_ae",
        "OM2M_ACTUATORS_AE": "actuators_ae",
        "OM2M_DATA_CNT": "data_cnt",
        "OM2M_NOTIFY_URL": "notify_url",
    }
    for env_key, field_name in str_map.items():
        val = _get(env_key)
        if val is not None:
            kwargs[field_name] = val

    target_cse = _get("OM2M_ACTUATOR_TARGET_CSE")
    if target_cse is not None:
        normalized = target_cse.lower()
        if normalized in ("in", "mn"):
            kwargs["actuator_target_cse"] = normalized

    power_raw = _get("OM2M_POWER_BUDGET_W")
    if power_raw is not None:
        kwargs["power_budget_w"] = float(power_raw)

    timeout_raw = _get("OM2M_TIMEOUT_SEC")
    if timeout_raw is not None:
        kwargs["timeout_sec"] = float(timeout_raw)

    return OM2MConfig(**kwargs)
