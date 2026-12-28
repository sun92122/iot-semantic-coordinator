"""Scenario generators A-D including 24-hour (1,440-step) smart classroom trace."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Optional

from coordinator.models import DEFAULT_DEVICE_POWERS, DeviceState, Rule


def make_classroom_device_states(
    on_devices: Optional[set[str]] = None,
    timestamp: int = 1733804254,
) -> dict[str, DeviceState]:
    """Create initial device state table for the 5-appliance smart classroom."""
    active = on_devices or set()
    devices = ["AC", "Ventilation", "Dehumidifier", "Lamp", "WaterHeater"]
    return {
        d: DeviceState(
            state=("ON" if d in active else "OFF"),
            power_w=DEFAULT_DEVICE_POWERS[d],
            last_switch_ts=(timestamp - 600 if timestamp > 600 else 0),
        )
        for d in devices
    }


def scenario_a_lab7_conflict(
    timestamp: int = 1733804254,
    temperature_c: float = 32.0,
    humidity_pct: float = 85.0,
    power_budget_w: float = 3000.0,
) -> tuple[dict[str, DeviceState], list[Rule], float]:
    """Scenario A: Lab 7 extreme semantic conflict (32C, 85% RH, unoccupied, overload).

    Expected (Proposed):
      Selected {R2, R3, R5} (total weight 15.0), Conflict Rate = 0%,
      deduplicated dispatch_commands count = 2 (AC OFF, Lamp ON).
    """
    # AC starts ON so FCFS visibly flickers ON -> OFF -> OFF -> ON and safety AC OFF fires.
    states = make_classroom_device_states(on_devices={"AC"}, timestamp=timestamp)
    states["AC"].power_w = 1500.0
    states["Lamp"].power_w = 300.0

    rules = [
        Rule(
            rule_id="R1",
            target_device="AC",
            action="ON",
            power_w=1500.0,
            base_priority=0.65,
            base_weight=5.0,
            sensor_value=temperature_c,
            threshold=30.0,
            max_deviation=10.0,
            reference_urgency=0.2,
            weight_scale=10.0,
            is_safety_critical=False,
            condition_active=(temperature_c >= 30.0),
            description=f"溫度偏高 ({temperature_c:.1f}°C > 30°C) → 開啟冷氣",
        ),
        Rule(
            rule_id="R2",
            target_device="AC",
            action="OFF",
            power_w=1500.0,
            base_priority=0.55,
            base_weight=4.0,
            is_boolean_sensor=True,
            sensor_value=0.0,
            threshold=1.0,
            max_deviation=1.0,
            is_safety_critical=False,
            description="PIR 偵測教室無人 → 關閉冷氣節能",
        ),
        Rule(
            rule_id="R3",
            target_device="AC",
            action="OFF",
            power_w=1500.0,
            base_priority=1.00,
            base_weight=8.0,
            sensor_value=3200.0,
            threshold=power_budget_w,
            max_deviation=1000.0,
            reference_urgency=0.2,
            weight_scale=10.0,
            is_safety_critical=True,
            description=f"用電超過上限 ({power_budget_w:.0f} W) → 安全強制關閉冷氣",
        ),
        Rule(
            rule_id="R4",
            target_device="AC",
            action="ON",
            power_w=1500.0,
            base_priority=0.70,
            base_weight=7.0,
            sensor_value=humidity_pct,
            threshold=70.0,
            max_deviation=30.0,
            reference_urgency=0.5,
            weight_scale=10.0,
            is_safety_critical=False,
            description=f"濕度過高 ({humidity_pct:.0f}% > 70%) → 開啟冷氣除濕",
        ),
        Rule(
            rule_id="R5",
            target_device="Lamp",
            action="ON",
            power_w=300.0,
            base_priority=0.60,
            base_weight=3.0,
            is_boolean_sensor=True,
            sensor_value=1.0,
            threshold=0.5,
            max_deviation=1.0,
            is_safety_critical=False,
            description="教室照度不足 → 開啟照明",
        ),
    ]
    return states, rules, float(power_budget_w)


def scenario_b_classroom_budget(
    timestamp: int = 1733804254,
    power_budget_w: float = 3000.0,
    temperature_c: float = 33.0,
) -> tuple[dict[str, DeviceState], list[Rule], float]:
    """Scenario B: Smart classroom 5-appliance power budget (4,300 W demand vs 3,000 W).

    Calibrated weights at temperature_c = 33.0:
      R1 (AC, 1500W) = 9, R2 (Ventilation, 500W) = 8, R3 (Dehumidifier, 800W) = 6,
      R4 (Lamp, 300W) = 7, R5 (WaterHeater, 1200W) = 3.
    - At 3,000 W: {R1, R2, R4} (2,300 W, W=24) strictly beats {R2, R3, R4, R5} (2,800 W, W=24).
    - At 2,000 W: {R2, R3, R4} (1,600 W, W=21) wins; AC & WaterHeater queued.
    """
    states = make_classroom_device_states(on_devices=set(), timestamp=timestamp)
    r1_active = temperature_c >= 26.0
    r1_sensor = max(26.0, temperature_c)
    rules = [
        Rule(
            rule_id="R1",
            target_device="AC",
            action="ON",
            power_w=1500.0,
            base_priority=0.80,
            base_weight=9.0,
            sensor_value=r1_sensor,
            threshold=26.0,
            max_deviation=10.0,
            reference_urgency=0.7,
            weight_scale=10.0,
            is_safety_critical=False,
            condition_active=r1_active,
            description=f"室內高溫 ({temperature_c:.1f}°C) → 開啟冷氣 (1,500 W)",
        ),
        Rule(
            rule_id="R2",
            target_device="Ventilation",
            action="ON",
            power_w=500.0,
            base_priority=0.85,
            base_weight=8.0,
            sensor_value=1100.0,
            threshold=800.0,
            max_deviation=600.0,
            reference_urgency=0.5,
            weight_scale=10.0,
            is_safety_critical=False,
            description="CO₂ 濃度偏高 (1,100 ppm) → 開啟換氣扇 (500 W)",
        ),
        Rule(
            rule_id="R3",
            target_device="Dehumidifier",
            action="ON",
            power_w=800.0,
            base_priority=0.65,
            base_weight=6.0,
            sensor_value=78.0,
            threshold=65.0,
            max_deviation=26.0,
            reference_urgency=0.5,
            weight_scale=10.0,
            is_safety_critical=False,
            description="相對濕度過高 (78%) → 開啟除濕機 (800 W)",
        ),
        Rule(
            rule_id="R4",
            target_device="Lamp",
            action="ON",
            power_w=300.0,
            base_priority=0.60,
            base_weight=7.0,
            is_boolean_sensor=True,
            sensor_value=1.0,
            threshold=0.5,
            max_deviation=1.0,
            is_safety_critical=False,
            description="上課有人且照度不足 → 開啟照明 (300 W)",
        ),
        Rule(
            rule_id="R5",
            target_device="WaterHeater",
            action="ON",
            power_w=1200.0,
            base_priority=0.35,
            base_weight=3.0,
            sensor_value=48.0,
            threshold=55.0,
            max_deviation=20.0,
            reference_urgency=0.35,
            weight_scale=10.0,
            is_safety_critical=False,
            description="飲水/熱水溫度偏低 (48°C) → 開啟熱水器 (1,200 W)",
        ),
    ]
    if not r1_active:
        rules = [r for r in rules if r.rule_id != "R1"]
    return states, rules, float(power_budget_w)


@dataclass
class ClassroomStepEnv:
    """One minute slice of the 24-hour (1,440-step) smart classroom environment trace."""

    step: int
    timestamp: int
    hour: float
    occupied: bool
    outdoor_temp_c: float
    target_temp_c: float
    temp_sensor_c: float
    humidity_pct: float
    co2_ppm: float
    lux: float
    water_draw_event: bool
    heater_demand: bool
    window_open_event: bool
    overload_safety_event: bool
    temp_noise_c: float
    hum_noise_pct: float = 0.0
    power_budget_w: float = 3000.0


def generate_scenario_c_trace(
    steps: int = 1440,
    power_budget_w: float = 3000.0,
    seed: int = 42,
    start_ts: int = 1733788800,
) -> list[ClassroomStepEnv]:
    """Generate deterministic 24-hour (1,440 x 1 min) smart classroom sensor trace."""
    rng = random.Random(seed)
    trace: list[ClassroomStepEnv] = []

    for t in range(steps):
        hour = (t / 60.0) % 24.0
        # Occupied during class hours: 08:00-12:00, 13:00-17:30, 18:30-21:00
        occupied = (8.0 <= hour < 12.0) or (13.0 <= hour < 17.5) or (18.5 <= hour < 21.0)
        # Diurnal outdoor temperature wave (22C at 04:00, 34.5C at 14:00)
        outdoor_temp = 27.5 + 7.0 * math.sin(2.0 * math.pi * (hour - 8.5) / 24.0) + rng.uniform(-0.3, 0.3)
        # Ambient indoor baseline influenced by occupancy and solar gain
        base_indoor = outdoor_temp + (1.8 if occupied else -0.6)
        # Humidity higher in morning/afternoon rainband
        humidity = 64.0 + 18.0 * math.sin(2.0 * math.pi * (hour - 6.0) / 24.0) + rng.uniform(-2.0, 2.0)
        if 10.0 <= hour < 12.0 or 14.0 <= hour < 16.5:
            humidity += 10.0
        humidity = max(40.0, min(95.0, humidity))

        # CO2 surges when occupied
        co2 = (1050.0 if occupied else 460.0) + (280.0 if (9.0 <= hour < 11.5 or 14.0 <= hour < 16.5) else 0.0)
        co2 += rng.uniform(-35.0, 35.0)

        # Lux lower in morning/evening classes
        if 8.0 <= hour < 17.0:
            lux = 320.0 + 180.0 * math.sin(math.pi * (hour - 7.5) / 10.0)
        else:
            lux = 90.0
        lux += rng.uniform(-20.0, 20.0)

        # Scheduled break/prep hot water draw events (7 episodes across 24h)
        water_draw_event = t in {450, 570, 690, 810, 930, 1050, 1170}
        # Occasional chilly early morning heater demand
        heater_demand = (6.0 <= hour < 7.2) and outdoor_temp < 22.8
        # Natural ventilation window open episodes triggering semantic conflicts with AC
        window_open_event = (
            (9.3 <= hour < 9.45)
            or (13.4 <= hour < 13.55)
            or (15.8 <= hour < 15.95)
            or (19.2 <= hour < 19.35)
        )
        # Occasional simulated safety overload warning
        overload_safety_event = (14.65 <= hour < 14.72) or (11.15 <= hour < 11.20)
        # Boundary jitter around single thresholds to expose thrashing in stateless baselines
        temp_noise = rng.uniform(-0.55, 0.55)
        hum_noise = rng.uniform(-1.8, 1.8)

        trace.append(
            ClassroomStepEnv(
                step=t,
                timestamp=start_ts + t * 60,
                hour=round(hour, 3),
                occupied=occupied,
                outdoor_temp_c=round(outdoor_temp, 2),
                target_temp_c=26.0,
                temp_sensor_c=round(base_indoor, 2),
                humidity_pct=round(humidity, 1),
                co2_ppm=round(co2, 1),
                lux=round(max(0.0, lux), 1),
                water_draw_event=water_draw_event,
                heater_demand=heater_demand,
                window_open_event=window_open_event,
                overload_safety_event=overload_safety_event,
                temp_noise_c=round(temp_noise, 3),
                hum_noise_pct=round(hum_noise, 3),
                power_budget_w=power_budget_w,
            )
        )
    return trace


def build_rules_from_env(
    env: ClassroomStepEnv,
    indoor_temp_c: float,
    indoor_humidity_pct: float,
    indoor_co2_ppm: float,
    current_devices: dict[str, DeviceState],
    water_temp_c: float = 55.0,
    water_demand_until_ts: int = 0,
) -> list[Rule]:
    """Generate stateless SPARQL-style semantic rules from live classroom sensors."""
    rules: list[Rule] = []
    t = env.timestamp
    eff_temp = indoor_temp_c + env.temp_noise_c
    eff_hum = indoor_humidity_pct + env.hum_noise_pct

    # --- Temperature / AC rules (single threshold 26.5C -> exposes boundary thrashing!) ---
    if env.occupied and eff_temp > 26.5:
        rules.append(
            Rule(
                rule_id="C_AC_ON_TEMP",
                target_device="AC",
                action="ON",
                power_w=1500.0,
                base_priority=0.72,
                sensor_value=eff_temp,
                threshold=26.5,
                max_deviation=8.0,
                valid_until_ts=t + 60,
            )
        )
    elif not env.occupied:
        rules.append(
            Rule(
                rule_id="C_AC_OFF_EMPTY",
                target_device="AC",
                action="OFF",
                power_w=1500.0,
                base_priority=0.62,
                is_boolean_sensor=True,
                valid_until_ts=t + 60,
            )
        )
    elif eff_temp <= 26.5:
        rules.append(
            Rule(
                rule_id="C_AC_OFF_COOL",
                target_device="AC",
                action="OFF",
                power_w=1500.0,
                base_priority=0.60,
                sensor_value=eff_temp,
                threshold=26.5,
                max_deviation=6.0,
                valid_until_ts=t + 60,
            )
        )

    # --- Safety overload protection rule ---
    if env.overload_safety_event:
        rules.append(
            Rule(
                rule_id="C_SAFE_AC_OFF",
                target_device="AC",
                action="OFF",
                power_w=1500.0,
                base_priority=1.0,
                sensor_value=3350.0,
                threshold=env.power_budget_w,
                max_deviation=1000.0,
                is_safety_critical=True,
                valid_until_ts=t + 60,
            )
        )

    # --- Ventilation (CO2 / health) ---
    if env.occupied and indoor_co2_ppm > 760.0:
        rules.append(
            Rule(
                rule_id="C_VENT_ON",
                target_device="Ventilation",
                action="ON",
                power_w=500.0,
                base_priority=0.85,
                sensor_value=indoor_co2_ppm,
                threshold=760.0,
                max_deviation=600.0,
                valid_until_ts=t + 60,
            )
        )
    elif (not env.occupied) or indoor_co2_ppm <= 760.0:
        if current_devices.get("Ventilation", DeviceState()).normalized_state() == "ON":
            rules.append(
                Rule(
                    rule_id="C_VENT_OFF",
                    target_device="Ventilation",
                    action="OFF",
                    power_w=500.0,
                    base_priority=0.55,
                    sensor_value=indoor_co2_ppm,
                    threshold=760.0,
                    max_deviation=400.0,
                    valid_until_ts=t + 60,
                )
            )

    # --- Dehumidifier (single threshold 66% RH -> exposes boundary thrashing!) ---
    if env.occupied and eff_hum > 66.0:
        rules.append(
            Rule(
                rule_id="C_DEHUM_ON",
                target_device="Dehumidifier",
                action="ON",
                power_w=800.0,
                base_priority=0.65,
                sensor_value=eff_hum,
                threshold=66.0,
                max_deviation=25.0,
                valid_until_ts=t + 60,
            )
        )
        # Lab 7 style dual trigger on AC ON when very humid
        if eff_hum > 82.0:
            rules.append(
                Rule(
                    rule_id="C_AC_ON_HUM",
                    target_device="AC",
                    action="ON",
                    power_w=1500.0,
                    base_priority=0.68,
                    sensor_value=eff_hum,
                    threshold=75.0,
                    max_deviation=25.0,
                    valid_until_ts=t + 60,
                )
            )
    elif eff_hum <= 66.0 or not env.occupied:
        if current_devices.get("Dehumidifier", DeviceState()).normalized_state() == "ON":
            rules.append(
                Rule(
                    rule_id="C_DEHUM_OFF",
                    target_device="Dehumidifier",
                    action="OFF",
                    power_w=800.0,
                    base_priority=0.50,
                    sensor_value=eff_hum,
                    threshold=66.0,
                    max_deviation=25.0,
                    valid_until_ts=t + 60,
                )
            )

    # --- Lighting (Lamp, 300 W) ---
    if env.occupied and env.lux < 450.0:
        rules.append(
            Rule(
                rule_id="C_LAMP_ON",
                target_device="Lamp",
                action="ON",
                power_w=300.0,
                base_priority=0.60,
                sensor_value=env.lux,
                threshold=450.0,
                max_deviation=350.0,
                valid_until_ts=t + 60,
            )
        )
    elif (not env.occupied) or env.lux > 500.0:
        if current_devices.get("Lamp", DeviceState()).normalized_state() == "ON":
            rules.append(
                Rule(
                    rule_id="C_LAMP_OFF",
                    target_device="Lamp",
                    action="OFF",
                    power_w=300.0,
                    base_priority=0.50,
                    is_boolean_sensor=True,
                    valid_until_ts=t + 60,
                )
            )

    # --- Projector (400 W, active during occupied lectures) ---
    if env.occupied:
        rules.append(
            Rule(
                rule_id="C_PROJ_ON",
                target_device="Projector",
                action="ON",
                power_w=400.0,
                base_priority=0.58,
                is_boolean_sensor=True,
                valid_until_ts=t + 60,
            )
        )
    else:
        if current_devices.get("Projector", DeviceState()).normalized_state() == "ON":
            rules.append(
                Rule(
                    rule_id="C_PROJ_OFF",
                    target_device="Projector",
                    action="OFF",
                    power_w=400.0,
                    base_priority=0.50,
                    is_boolean_sensor=True,
                    valid_until_ts=t + 60,
                )
            )

    # --- Convenience appliance: WaterHeater (closed-loop tank temp, tests starvation & aging!) ---
    if water_temp_c < 54.0 and t <= water_demand_until_ts:
        rules.append(
            Rule(
                rule_id="C_WH_ON",
                target_device="WaterHeater",
                action="ON",
                power_w=1200.0,
                base_priority=0.35,
                sensor_value=water_temp_c,
                threshold=55.0,
                max_deviation=15.0,
                valid_until_ts=water_demand_until_ts,
            )
        )
    else:
        if current_devices.get("WaterHeater", DeviceState()).normalized_state() == "ON":
            rules.append(
                Rule(
                    rule_id="C_WH_OFF",
                    target_device="WaterHeater",
                    action="OFF",
                    power_w=1200.0,
                    base_priority=0.45,
                    is_boolean_sensor=True,
                    valid_until_ts=t + 60,
                )
            )

    # --- Semantic conflict events: Window OPEN vs AC/Dehumidifier, Heater vs AC ---
    if env.window_open_event:
        rules.append(
            Rule(
                rule_id="C_WIN_OPEN",
                target_device="Window",
                action="OPEN",
                power_w=0.0,
                base_priority=0.55,
                is_boolean_sensor=True,
                valid_until_ts=t + 60,
            )
        )
    elif current_devices.get("Window", DeviceState()).normalized_state() == "OPEN":
        rules.append(
            Rule(
                rule_id="C_WIN_CLOSE",
                target_device="Window",
                action="CLOSE",
                power_w=0.0,
                base_priority=0.55,
                is_boolean_sensor=True,
                valid_until_ts=t + 60,
            )
        )

    if env.heater_demand:
        rules.append(
            Rule(
                rule_id="C_HEATER_ON",
                target_device="Heater",
                action="ON",
                power_w=1500.0,
                base_priority=0.65,
                sensor_value=env.outdoor_temp_c,
                threshold=23.0,
                max_deviation=10.0,
                valid_until_ts=t + 60,
            )
        )
    elif current_devices.get("Heater", DeviceState()).normalized_state() == "ON":
        rules.append(
            Rule(
                rule_id="C_HEATER_OFF",
                target_device="Heater",
                action="OFF",
                power_w=1500.0,
                base_priority=0.50,
                is_boolean_sensor=True,
                valid_until_ts=t + 60,
            )
        )

    return rules


def generate_scalability_instance(
    num_rules: int,
    seed: int = 100,
    power_budget_w: float = 5000.0,
) -> tuple[dict[str, DeviceState], list[Rule], float]:
    """Generate a synthetic stress-test instance with N rules and direct/semantic conflicts."""
    rng = random.Random(seed)
    num_devices = max(4, num_rules // 2)
    devices: dict[str, DeviceState] = {}
    special_names = ["AC", "Heater", "Window", "Dehumidifier", "Ventilation", "Lamp", "WaterHeater"]
    dev_names: list[str] = []
    for i in range(num_devices):
        name = special_names[i] if i < len(special_names) else f"Dev_{i}"
        dev_names.append(name)
        power = DEFAULT_DEVICE_POWERS.get(name, float(rng.choice([200, 300, 500, 800, 1000, 1200, 1500])))
        devices[name] = DeviceState(state="OFF", power_w=power, last_switch_ts=0)

    rules: list[Rule] = []
    for i in range(num_rules):
        dev = dev_names[i % len(dev_names)]
        if dev == "Window":
            action = rng.choice(["OPEN", "CLOSE"])
        else:
            action = "ON" if (i < num_devices or rng.random() < 0.7) else "OFF"
        rules.append(
            Rule(
                rule_id=f"S_{i+1}",
                target_device=dev,
                action=action,
                power_w=devices[dev].power_w,
                base_priority=round(rng.uniform(0.25, 0.95), 3),
                sensor_value=round(rng.uniform(25.0, 40.0), 2),
                threshold=26.0,
                max_deviation=15.0,
                is_safety_critical=(i == 0 and rng.random() < 0.5),
            )
        )
    return devices, rules, power_budget_w


def scenario_3_semantic_and_dedup(
    timestamp: int = 1733804254,
    power_budget_w: float = 2000.0,
    temperature_c: float = 34.0,
) -> tuple[dict[str, DeviceState], list[Rule], float]:
    """Scenario 3: Cross-device semantic antagonism + double-triggered AC ON deduplication.

    Demonstrates:
      - Device-action aggregation charges AC ON (1,500 W) ONCE despite R1 & R2 both firing.
      - Semantic conflict edges exclude Window OPEN (R3) and Heater ON (R4) against AC ON.
      - Under 2,000 W: Proposed picks {R1, R2, R5} (1,800 W, 0% conflict, 2 HTTP commands).
      - Greedy (W/p) traps itself by picking 0 W Window OPEN first, blocking AC ON!
      - FCFS turns on AC + Heater + Window + Lamp simultaneously (3,300 W OVERLOAD).
    """
    states = make_classroom_device_states(on_devices=set(), timestamp=timestamp)
    states["Heater"] = DeviceState(
        state="OFF",
        power_w=DEFAULT_DEVICE_POWERS["Heater"],
        last_switch_ts=(timestamp - 600 if timestamp > 600 else 0),
    )
    states["Window"] = DeviceState(
        state="CLOSE",
        power_w=DEFAULT_DEVICE_POWERS["Window"],
        last_switch_ts=(timestamp - 600 if timestamp > 600 else 0),
    )

    rules = [
        Rule(
            rule_id="R1",
            target_device="AC",
            action="ON",
            power_w=1500.0,
            base_priority=0.75,
            base_weight=8.0,
            sensor_value=temperature_c,
            threshold=26.0,
            max_deviation=10.0,
            reference_urgency=0.8,
            weight_scale=10.0,
            is_safety_critical=False,
            condition_active=(temperature_c >= 26.0),
            description=f"室內高溫 ({temperature_c:.1f}°C) → 開啟冷氣 (1,500 W)",
        ),
        Rule(
            rule_id="R2",
            target_device="AC",
            action="ON",
            power_w=1500.0,
            base_priority=0.68,
            base_weight=7.0,
            sensor_value=85.0,
            threshold=70.0,
            max_deviation=30.0,
            reference_urgency=0.5,
            weight_scale=10.0,
            is_safety_critical=False,
            description="濕度過高 (85%) → 同樣要求開啟冷氣 (聚合後僅計 1 次 1,500 W)",
        ),
        Rule(
            rule_id="R3",
            target_device="Window",
            action="OPEN",
            power_w=0.0,
            base_priority=0.55,
            base_weight=5.0,
            is_boolean_sensor=True,
            is_safety_critical=False,
            description="自然通風排程 → 開窗 (0 W，與冷氣/暖氣語意衝突)",
        ),
        Rule(
            rule_id="R4",
            target_device="Heater",
            action="ON",
            power_w=1500.0,
            base_priority=0.50,
            base_weight=4.0,
            is_boolean_sensor=True,
            is_safety_critical=False,
            description="誤觸發情境 → 開啟暖氣 (1,500 W，與冷氣/開窗語意衝突)",
        ),
        Rule(
            rule_id="R5",
            target_device="Lamp",
            action="ON",
            power_w=300.0,
            base_priority=0.60,
            base_weight=6.0,
            is_boolean_sensor=True,
            is_safety_critical=False,
            description="教室照度不足 → 開啟照明 (300 W)",
        ),
    ]
    return states, rules, float(power_budget_w)


def scenario_4_safety_override_vs_aging(
    timestamp: int = 1733804254,
    wait_minutes: float = 60.0,
    power_budget_w: float = 3000.0,
) -> tuple[dict[str, DeviceState], list[Rule], float, dict[str, float]]:
    """Scenario 4: Extreme 60-min aging vs safety-critical overload protection.

    Uses canonical normalized formula W_i(t) = 0.5P + 0.3U(t) + 0.2F(t) + M_safe(5.0).
    Even after 60 minutes (F(60) = 1 - e^-6 ≈ 0.9975), aged rules stay strictly below
    R_SAFE (W ≈ 5.62) and can never override safety/overload protection.
    """
    states = make_classroom_device_states(
        on_devices={"AC", "Ventilation", "Lamp"}, timestamp=timestamp
    )
    rules = [
        Rule(
            rule_id="R_SAFE",
            target_device="AC",
            action="OFF",
            power_w=1500.0,
            base_priority=1.00,
            sensor_value=3400.0,
            threshold=power_budget_w,
            max_deviation=1000.0,
            is_safety_critical=True,
            description=f"用電超限 ({power_budget_w:.0f} W) → 安全強制關閉冷氣 (M_safe=+5.0)",
        ),
        Rule(
            rule_id="R1_AGED",
            target_device="AC",
            action="ON",
            power_w=1500.0,
            base_priority=0.75,
            sensor_value=36.0,
            threshold=26.0,
            max_deviation=10.0,
            is_safety_critical=False,
            description=f"高溫冷氣請求（已等待 {wait_minutes:.0f} 分鐘，F≈0.998）",
        ),
        Rule(
            rule_id="R5_AGED",
            target_device="WaterHeater",
            action="ON",
            power_w=1200.0,
            base_priority=0.35,
            sensor_value=45.0,
            threshold=55.0,
            max_deviation=20.0,
            is_safety_critical=False,
            description=f"熱水器請求（已等待 {wait_minutes:.0f} 分鐘，F≈0.998）",
        ),
        Rule(
            rule_id="R4",
            target_device="Lamp",
            action="ON",
            power_w=300.0,
            base_priority=0.60,
            is_boolean_sensor=True,
            is_safety_critical=False,
            description="教室照度不足 → 維持照明 (300 W)",
        ),
    ]
    external_wait = {"R1_AGED": float(wait_minutes), "R5_AGED": float(wait_minutes)}
    return states, rules, float(power_budget_w), external_wait


def scenario_5_thrashing_cooldown_trace(
    timestamp: int = 1733804254,
    power_budget_w: float = 3000.0,
) -> tuple[dict[str, DeviceState], list[dict], float]:
    """Scenario 5: 6-step threshold jitter around 26.5C + safety cooldown override.

    Steps 0-4 oscillate every 60 s around 26.5C; Step 5 (+270 s, still inside the
    300 s cooldown window) injects a safety-critical overload event to prove that
    safety protection immediately breaks the cooldown lock.
    """
    states = make_classroom_device_states(on_devices=set(), timestamp=timestamp)
    profile = [
        (0, 26.8, False, "門檻上方微熱 (26.8°C)"),
        (60, 26.2, False, "冷氣吹降抖動 (26.2°C)"),
        (120, 26.9, False, "門檻上方回彈 (26.9°C)"),
        (180, 26.1, False, "雜訊跌破門檻 (26.1°C)"),
        (240, 26.7, False, "門檻上方回彈 (26.7°C)"),
        (270, 26.8, True, "突發 3,350 W 安全過載！"),
    ]
    steps: list[dict] = []
    for idx, (offset_s, temp_c, is_overload, note) in enumerate(profile):
        ts = timestamp + offset_s
        step_rules: list[Rule] = []
        if temp_c > 26.5:
            step_rules.append(
                Rule(
                    rule_id="R_AC_ON",
                    target_device="AC",
                    action="ON",
                    power_w=1500.0,
                    base_priority=0.72,
                    sensor_value=temp_c,
                    threshold=26.5,
                    max_deviation=8.0,
                    is_safety_critical=False,
                    description=f"{temp_c:.1f}°C > 26.5°C → 開冷氣",
                )
            )
        else:
            step_rules.append(
                Rule(
                    rule_id="R_AC_OFF",
                    target_device="AC",
                    action="OFF",
                    power_w=1500.0,
                    base_priority=0.68,
                    sensor_value=temp_c,
                    threshold=26.5,
                    max_deviation=6.0,
                    is_safety_critical=False,
                    description=f"{temp_c:.1f}°C ≤ 26.5°C → 關冷氣",
                )
            )
        if is_overload:
            step_rules.append(
                Rule(
                    rule_id="R_SAFE",
                    target_device="AC",
                    action="OFF",
                    power_w=1500.0,
                    base_priority=1.00,
                    sensor_value=3350.0,
                    threshold=power_budget_w,
                    max_deviation=1000.0,
                    is_safety_critical=True,
                    description="用電突發超限 3,350 W → 安全破鎖關冷氣",
                )
            )
        steps.append(
            {
                "step": idx + 1,
                "offset_s": offset_s,
                "timestamp": ts,
                "temp_c": temp_c,
                "overload_event": is_overload,
                "note": note,
                "rules": step_rules,
            }
        )
    return states, steps, float(power_budget_w)
