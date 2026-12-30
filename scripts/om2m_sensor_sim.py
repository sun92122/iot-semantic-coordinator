"""Virtual sensor injector posting real m2m:cin readings to Eclipse OM2M MN-CSE.

Usage:
    uv run om2m-sim --scenario 1 --dry-run
    uv run om2m-sim --scenario 2
    uv run om2m-sim --temp 33 --humidity 85 --power 3200
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any, Optional

from coordinator.om2m_bridge import om2m_post
from coordinator.om2m_config import OM2MConfig, load_om2m_config

SCENARIO_PRESETS: dict[str, dict[str, float]] = {
    "1": {
        "Temperature": 32.0,
        "Humidity": 85.0,
        "Occupancy": 0.0,
        "TotalPower": 3200.0,
        "Illuminance": 150.0,
    },
    "2": {
        "Temperature": 33.0,
        "Humidity": 78.0,
        "Occupancy": 1.0,
        "Illuminance": 200.0,
        "CO2": 1100.0,
        "WaterTemperature": 48.0,
        "TotalPower": 2500.0,
    },
    "3": {
        "Temperature": 31.5,
        "Humidity": 72.0,
        "Occupancy": 1.0,
        "Illuminance": 220.0,
        "CO2": 900.0,
        "TotalPower": 1900.0,
    },
    "4": {
        "Temperature": 34.0,
        "Humidity": 80.0,
        "Occupancy": 1.0,
        "Illuminance": 180.0,
        "WaterTemperature": 45.0,
        "TotalPower": 3400.0,
    },
}


def push_sensor_readings(
    config: OM2MConfig,
    readings: dict[str, float],
    cse: str = "mn",
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """POST m2m:cin readings for each sensor to the target OM2M CSE."""
    origin = config.effective_origin(cse)
    ts = int(time.time())
    results: list[dict[str, Any]] = []

    for sensor, value in readings.items():
        url = config.sensor_data_url(sensor, cse=cse)
        payload = {
            "m2m:cin": {
                "cnf": "text/plain:0",
                "con": json.dumps(
                    {"sensor": sensor, "value": float(value), "ts": ts},
                    separators=(",", ":"),
                ),
            }
        }
        if dry_run:
            results.append(
                {
                    "sensor": sensor,
                    "value": float(value),
                    "url": url,
                    "status": "DRY_RUN",
                    "ok": True,
                    "payload": payload,
                }
            )
            continue

        st, _, err = om2m_post(url, origin, ty=4, payload=payload, timeout=config.timeout_sec)
        ok = st is not None and 200 <= st < 300
        results.append(
            {
                "sensor": sensor,
                "value": float(value),
                "url": url,
                "status_code": st,
                "status": f"HTTP {st}" if ok else f"ERROR ({err or st})",
                "ok": ok,
                "error": None if ok else err,
            }
        )
    return results


def sim_cli(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Push virtual sensor m2m:cin readings to Eclipse OM2M MN-CSE/IN-CSE."
    )
    parser.add_argument("--scenario", choices=["1", "2", "3", "4"], default=None, help="Preset scenario readings")
    parser.add_argument("--temp", type=float, default=None, help="Temperature (°C)")
    parser.add_argument("--humidity", type=float, default=None, help="Humidity (%%)")
    parser.add_argument("--occupancy", type=float, default=None, help="Occupancy (0 or 1)")
    parser.add_argument("--illuminance", type=float, default=None, help="Illuminance (lx)")
    parser.add_argument("--co2", type=float, default=None, help="CO2 (ppm)")
    parser.add_argument("--power", type=float, default=None, help="TotalPower (W)")
    parser.add_argument("--water-temp", type=float, default=None, help="WaterTemperature (°C)")
    parser.add_argument("--cse", choices=["mn", "in"], default="mn", help="Target CSE for sensor CIN writes")
    parser.add_argument("--dry-run", action="store_true", help="Print planned requests without sending")
    parser.add_argument("--json", action="store_true", help="Output raw JSON report")
    args = parser.parse_args(argv)

    readings: dict[str, float] = {}
    if args.scenario:
        readings.update(SCENARIO_PRESETS[args.scenario])

    overrides = {
        "Temperature": args.temp,
        "Humidity": args.humidity,
        "Occupancy": args.occupancy,
        "Illuminance": args.illuminance,
        "CO2": args.co2,
        "TotalPower": args.power,
        "WaterTemperature": args.water_temp,
    }
    for key, val in overrides.items():
        if val is not None:
            readings[key] = float(val)

    if not readings:
        parser.error("Provide --scenario {1,2,3,4} or at least one sensor flag (e.g. --temp 33).")

    config = load_om2m_config()
    results = push_sensor_readings(config, readings, cse=args.cse, dry_run=args.dry_run)
    all_ok = all(item["ok"] for item in results)

    if args.json:
        print(json.dumps({"ok": all_ok, "cse": args.cse, "results": results}, indent=2, ensure_ascii=False))
    else:
        mode_label = "DRY-RUN" if args.dry_run else "LIVE"
        print(f"=== OM2M Sensor Simulator ({mode_label}, CSE={args.cse.upper()}) ===")
        for item in results:
            print(f"  [{item['status']:<8}] {item['sensor']:<16} = {item['value']:<8} -> {item['url']}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(sim_cli())
