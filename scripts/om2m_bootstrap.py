"""Idempotent Eclipse OM2M IN-CSE / MN-CSE diagnostics and resource tree bootstrap CLI.

Usage:
    uv run om2m-check
    uv run om2m-check --json
    uv run om2m-init --dry-run
    uv run om2m-init --with-subscriptions
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any, Optional

from coordinator.om2m_bridge import (
    DEFAULT_ACTUATORS,
    DEFAULT_SENSORS,
    om2m_get,
    om2m_post,
    probe_om2m,
)
from coordinator.om2m_config import OM2MConfig, load_om2m_config


def _classify_post(status: Optional[int], err: Optional[str]) -> tuple[str, bool]:
    if status is not None and 200 <= status < 300:
        return "CREATED", True
    if status == 409:
        return "EXISTS", True
    return f"ERROR ({err or status})", False


def ensure_ae(
    parent_url: str,
    rn: str,
    api_id: str,
    origin: str,
    timeout: float,
    dry_run: bool = False,
) -> dict[str, Any]:
    payload = {"m2m:ae": {"rn": rn, "api": api_id, "rr": True}}
    if dry_run:
        return {
            "type": "AE",
            "url": f"{parent_url}/{rn}",
            "method": "POST",
            "ty": 2,
            "status": "DRY_RUN",
            "ok": True,
            "payload": payload,
        }
    st, _, err = om2m_post(parent_url, origin, ty=2, payload=payload, timeout=timeout)
    label, ok = _classify_post(st, err)
    return {
        "type": "AE",
        "url": f"{parent_url}/{rn}",
        "status_code": st,
        "status": label,
        "ok": ok,
        "error": None if ok else err,
    }


def ensure_cnt(
    parent_url: str,
    rn: str,
    origin: str,
    timeout: float,
    dry_run: bool = False,
) -> dict[str, Any]:
    payload = {"m2m:cnt": {"rn": rn}}
    if dry_run:
        return {
            "type": "CNT",
            "url": f"{parent_url}/{rn}",
            "method": "POST",
            "ty": 3,
            "status": "DRY_RUN",
            "ok": True,
            "payload": payload,
        }
    st, _, err = om2m_post(parent_url, origin, ty=3, payload=payload, timeout=timeout)
    label, ok = _classify_post(st, err)
    return {
        "type": "CNT",
        "url": f"{parent_url}/{rn}",
        "status_code": st,
        "status": label,
        "ok": ok,
        "error": None if ok else err,
    }


def ensure_initial_cin(
    data_url: str,
    device: str,
    initial_action: str,
    origin: str,
    timeout: float,
    dry_run: bool = False,
) -> dict[str, Any]:
    ts = int(time.time())
    payload = {
        "m2m:cin": {
            "cnf": "text/plain:0",
            "con": json.dumps(
                {"device": device, "action": initial_action, "ts": ts},
                separators=(",", ":"),
            ),
        }
    }
    if dry_run:
        return {
            "type": "CIN",
            "url": data_url,
            "method": "POST",
            "ty": 4,
            "status": "DRY_RUN",
            "ok": True,
            "payload": payload,
        }

    # Check latest CIN first so we never spam duplicate initial states
    la_status, _, _ = om2m_get(f"{data_url}/la", origin, timeout=timeout)
    if la_status is not None and 200 <= la_status < 300:
        return {
            "type": "CIN",
            "url": data_url,
            "status_code": la_status,
            "status": "EXISTS",
            "ok": True,
            "error": None,
        }

    st, _, err = om2m_post(data_url, origin, ty=4, payload=payload, timeout=timeout)
    label, ok = _classify_post(st, err)
    return {
        "type": "CIN",
        "url": data_url,
        "status_code": st,
        "status": label,
        "ok": ok,
        "error": None if ok else err,
    }


def ensure_sub(
    data_url: str,
    sub_rn: str,
    notify_url: str,
    origin: str,
    timeout: float,
    dry_run: bool = False,
) -> dict[str, Any]:
    payload = {
        "m2m:sub": {
            "rn": sub_rn,
            "nu": [notify_url],
            "nct": 2,
            "enc": {"net": [3]},
        }
    }
    if dry_run:
        return {
            "type": "SUB",
            "url": f"{data_url}/{sub_rn}",
            "method": "POST",
            "ty": 23,
            "status": "DRY_RUN",
            "ok": True,
            "payload": payload,
        }
    st, _, err = om2m_post(data_url, origin, ty=23, payload=payload, timeout=timeout)
    label, ok = _classify_post(st, err)
    return {
        "type": "SUB",
        "url": f"{data_url}/{sub_rn}",
        "status_code": st,
        "status": label,
        "ok": ok,
        "error": None if ok else err,
    }


def init_om2m_resources(
    config: OM2MConfig,
    target_cse: Optional[str] = None,
    with_subscriptions: bool = False,
    notify_url: Optional[str] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Create Sensors (on MN-CSE), Actuators (on target CSE), and optional SUBs idempotently."""
    act_cse = (target_cse or config.actuator_target_cse).strip().lower()
    if act_cse not in ("in", "mn"):
        act_cse = "in"

    mn_origin = config.effective_origin("mn")
    act_origin = config.effective_origin(act_cse)
    timeout = config.timeout_sec
    effective_notify = notify_url or config.notify_url

    steps: list[dict[str, Any]] = []

    # 1. Sensors AE + sensor containers + DATA sub-containers (+ optional SUB) on MN-CSE
    mn_root = config.cse_root_url("mn")
    steps.append(
        ensure_ae(
            mn_root,
            config.sensors_ae,
            "app.iot.sensors",
            mn_origin,
            timeout=timeout,
            dry_run=dry_run,
        )
    )
    sensors_ae_url = config.sensors_ae_url("mn")
    for sensor in DEFAULT_SENSORS:
        steps.append(ensure_cnt(sensors_ae_url, sensor, mn_origin, timeout=timeout, dry_run=dry_run))
        sensor_cnt_url = config.sensor_container_url(sensor, "mn")
        steps.append(
            ensure_cnt(sensor_cnt_url, config.data_cnt, mn_origin, timeout=timeout, dry_run=dry_run)
        )
        if with_subscriptions:
            steps.append(
                ensure_sub(
                    config.sensor_data_url(sensor, "mn"),
                    "SubCoordinator",
                    effective_notify,
                    mn_origin,
                    timeout=timeout,
                    dry_run=dry_run,
                )
            )

    # 2. Actuators AE + device containers + DATA sub-containers + initial CIN
    act_root = config.cse_root_url(act_cse)
    steps.append(
        ensure_ae(
            act_root,
            config.actuators_ae,
            "app.iot.actuators",
            act_origin,
            timeout=timeout,
            dry_run=dry_run,
        )
    )
    act_ae_url = config.actuators_ae_url(act_cse)
    for device, init_action in DEFAULT_ACTUATORS.items():
        steps.append(ensure_cnt(act_ae_url, device, act_origin, timeout=timeout, dry_run=dry_run))
        dev_cnt_url = config.actuator_container_url(device, act_cse)
        steps.append(
            ensure_cnt(dev_cnt_url, config.data_cnt, act_origin, timeout=timeout, dry_run=dry_run)
        )
        steps.append(
            ensure_initial_cin(
                config.actuator_data_url(device, act_cse),
                device,
                init_action,
                act_origin,
                timeout=timeout,
                dry_run=dry_run,
            )
        )

    counts = {"CREATED": 0, "EXISTS": 0, "DRY_RUN": 0, "ERROR": 0}
    all_ok = True
    for item in steps:
        st_label = str(item["status"])
        if st_label in counts:
            counts[st_label] += 1
        else:
            counts["ERROR"] += 1
        if not item.get("ok", False):
            all_ok = False

    return {
        "ok": all_ok,
        "dry_run": dry_run,
        "target_cse": act_cse,
        "with_subscriptions": with_subscriptions,
        "notify_url": effective_notify if with_subscriptions else None,
        "counts": counts,
        "steps": steps,
    }


def _print_probe_table(report: dict[str, Any]) -> None:
    print("=== Eclipse OM2M Connectivity Check ===")
    rows = [
        ("IN-CSE Root", report["in_cse"]),
        ("MN-CSE Root", report["mn_cse"]),
        ("MN -> IN Registration", report["mn_registered_in_in"]),
        ("Sensors AE (MN)", report["sensors_ae"]),
        (f"Actuators AE ({report['actuators_ae']['cse'].upper()})", report["actuators_ae"]),
    ]
    for label, info in rows:
        badge = "OK" if info["ok"] else "MISS"
        extra = f"HTTP {info['status']}" if info["status"] is not None else (info["error"] or "unreachable")
        print(f"  [{badge:<4}] {label:<24} {info['url']}  ({extra})")
    overall = "READY" if report["ready"] else "NOT READY"
    print(f"Overall: {overall}")


def check_cli(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only connectivity & resource check for Eclipse OM2M IN-CSE / MN-CSE."
    )
    parser.add_argument("--json", action="store_true", help="Output raw JSON report")
    args = parser.parse_args(argv)

    config = load_om2m_config()
    report = probe_om2m(config)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        _print_probe_table(report)
    return 0 if report["ready"] else 1


def init_cli(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotently initialize Sensors/Actuators resource tree on Eclipse OM2M."
    )
    parser.add_argument("--dry-run", action="store_true", help="Print planned requests without sending")
    parser.add_argument("--target-cse", choices=["in", "mn"], default=None, help="Target CSE for Actuators AE")
    parser.add_argument(
        "--with-subscriptions",
        action="store_true",
        help="Also register oneM2M SUB (ty=23) on Sensors/*/DATA pointing to Sidecar /api/v1/om2m/notify",
    )
    parser.add_argument("--notify-url", default=None, help="Override OM2M_NOTIFY_URL for subscriptions")
    parser.add_argument("--json", action="store_true", help="Output raw JSON report")
    args = parser.parse_args(argv)

    config = load_om2m_config()
    if args.with_subscriptions and not args.dry_run and not args.json:
        print(
            "Note: Registering SUB (ty=23) requires the Sidecar server to be running so "
            "Eclipse OM2M's vrq verification handshake succeeds."
        )

    report = init_om2m_resources(
        config,
        target_cse=args.target_cse,
        with_subscriptions=args.with_subscriptions,
        notify_url=args.notify_url,
        dry_run=args.dry_run,
    )

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        mode_label = "DRY-RUN" if report["dry_run"] else "LIVE"
        print(f"=== Eclipse OM2M Bootstrap ({mode_label}, Actuators -> {report['target_cse'].upper()}) ===")
        for item in report["steps"]:
            print(f"  [{item['status']:<7}] {item['type']:<3} {item['url']}")
        c = report["counts"]
        print(
            f"Summary: created={c['CREATED']}, exists={c['EXISTS']}, "
            f"dry_run={c['DRY_RUN']}, errors={c['ERROR']}"
        )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("check", "--check"):
        sys.exit(check_cli(sys.argv[2:]))
    sys.exit(init_cli())
