/* Pure JavaScript exact KCG-ILP & 5-baseline coordinator engine for GitHub Pages static mode.
 * Mirrors coordinator/ (weight_engine, conflict_graph, solver, queue_manager, api) and
 * simulator/scenarios.py with zero external dependencies and zero hardcoded scenario outputs.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.StaticDemoEngine = api;
  }
})(typeof window !== "undefined" ? window : globalThis, function () {
  "use strict";

  const DEFAULT_DEVICE_POWERS = {
    AC: 1500.0,
    Ventilation: 500.0,
    Dehumidifier: 800.0,
    Lamp: 300.0,
    WaterHeater: 1200.0,
    Heater: 1500.0,
    Projector: 400.0,
    Window: 0.0,
  };

  const VALID_MODES = ["fcfs", "static_priority", "greedy_ratio", "static_ilp", "proposed"];

  const MODE_LABELS = {
    fcfs: "FCFS (Lab 7)",
    static_priority: "Static Priority + CG",
    greedy_ratio: "Greedy (W/p) + CG",
    static_ilp: "Static-Weight ILP",
    proposed: "Proposed (Ours)",
  };

  const SCENARIO_META = {
    "1": {
      title: "劇本 1｜Lab 7 直接語意衝突",
      subtitle: "32°C、85% 濕度、無人與超限同時觸發，消解 AC ON/OFF 互斥閃爍",
    },
    "2": {
      title: "劇本 2｜智慧教室 3,000 W 滿載與省電平手",
      subtitle: "總需求 4,300 W，同為權重 24 時嚴格挑選省電 500 W 之組合 (2,300 W vs 2,800 W)",
    },
    "3": {
      title: "劇本 3｜跨裝置語意拮抗與雙 AC 聚合去重",
      subtitle: "R1/R2 雙重觸發 AC ON 僅計費一次 1,500 W，並排除開窗與暖氣語意衝突",
    },
    "4": {
      title: "劇本 4｜久等 60 分鐘老化 vs 安全規則絕對覆寫",
      subtitle: "有界老化 F(60)≈0.998 絕不壓過過載保護 R_SAFE (M_safe = +5.0)",
    },
    "5": {
      title: "劇本 5｜門檻震盪防抖動與安全破鎖",
      subtitle: "26.5°C 門檻上下雜訊 6 分鐘：冷卻鎖定抑制無謂開關，突發過載立即破鎖",
    },
  };

  const RAW_SEMANTIC_PAIRS = [
    [["AC", "ON"], ["Window", "OPEN"]],
    [["Heater", "ON"], ["AC", "ON"]],
    [["Heater", "ON"], ["Window", "OPEN"]],
    [["Dehumidifier", "ON"], ["Window", "OPEN"]],
    [["Humidifier", "ON"], ["Dehumidifier", "ON"]],
  ];

  const SEMANTIC_CONFLICTS = new Set();
  for (const [[d1, a1], [d2, a2]] of RAW_SEMANTIC_PAIRS) {
    SEMANTIC_CONFLICTS.add(`${d1}:${a1}|${d2}:${a2}`);
    SEMANTIC_CONFLICTS.add(`${d2}:${a2}|${d1}:${a1}`);
  }

  function normAction(a) {
    return String(a || "OFF").trim().toUpperCase();
  }

  function deepClone(obj) {
    return JSON.parse(JSON.stringify(obj));
  }

  function makeConfig(mode) {
    if (mode === "proposed") {
      return {
        alpha: 0.5,
        beta: 0.3,
        gamma: 0.2,
        kappa: 0.1,
        safety_boost: 5.0,
        aggregation_delta: 0.0,
        power_tie_break_eps: 1e-5,
        switching_penalty_lambda: 0.05,
        cooldown_seconds: 300,
      };
    }
    return {
      alpha: 0.5,
      beta: 0.3,
      gamma: 0.2,
      kappa: 0.1,
      safety_boost: 5.0,
      aggregation_delta: 0.0,
      power_tie_break_eps: 0.0,
      switching_penalty_lambda: 0.0,
      cooldown_seconds: 0,
    };
  }

  function conflictType(devA, actA, devB, actB) {
    const aa = normAction(actA);
    const ab = normAction(actB);
    if (devA === devB && aa !== ab) return "direct";
    if (SEMANTIC_CONFLICTS.has(`${devA}:${aa}|${devB}:${ab}`)) return "semantic";
    return null;
  }

  function resolveDevicePower(device, rules, states) {
    if (states && states[device] && Number(states[device].power_w) > 0) {
      return Number(states[device].power_w);
    }
    for (const r of rules || []) {
      if (r.target_device === device && r.power_w !== undefined && r.power_w !== null && Number(r.power_w) >= 0) {
        return Number(r.power_w);
      }
    }
    return Number(DEFAULT_DEVICE_POWERS[device] || 0.0);
  }

  function computeUrgency(rule) {
    if (
      rule.is_boolean_sensor ||
      rule.max_deviation === undefined ||
      rule.max_deviation === null ||
      rule.max_deviation <= 0 ||
      rule.sensor_value === undefined ||
      rule.sensor_value === null ||
      rule.threshold === undefined ||
      rule.threshold === null
    ) {
      return 0.5;
    }
    const raw = Math.abs(rule.sensor_value - rule.threshold) / rule.max_deviation;
    return Math.min(1.0, Math.max(0.0, raw));
  }

  function computeAging(waitMinutes, kappa) {
    const tWait = Math.max(0.0, waitMinutes || 0.0);
    if (tWait === 0.0) return 0.0;
    return Math.min(1.0, Math.max(0.0, 1.0 - Math.exp(-(kappa || 0.1) * tWait)));
  }

  function computeRuleWeight(rule, waitMinutes, cfg, staticOnly) {
    const hasBaseWeight = rule.base_weight !== undefined && rule.base_weight !== null;
    if (staticOnly) {
      if (hasBaseWeight) return Number(rule.base_weight);
      return cfg.alpha * rule.base_priority + (rule.is_safety_critical ? cfg.safety_boost : 0.0);
    }
    const u = computeUrgency(rule);
    const f = computeAging(waitMinutes, cfg.kappa);
    if (!hasBaseWeight) {
      return (
        cfg.alpha * rule.base_priority +
        cfg.beta * u +
        cfg.gamma * f +
        (rule.is_safety_critical ? cfg.safety_boost : 0.0)
      );
    }
    const uRef =
      rule.reference_urgency === undefined || rule.reference_urgency === null
        ? u
        : Number(rule.reference_urgency);
    const scale = rule.weight_scale !== undefined && rule.weight_scale !== null ? Number(rule.weight_scale) : 10.0;
    return Number(rule.base_weight) + scale * cfg.beta * (u - uRef) + scale * cfg.gamma * f;
  }

  function aggregateDeviceActions(rules, ruleWeights, states, cfg) {
    const grouped = new Map();
    for (const r of rules) {
      const act = normAction(r.action);
      const key = `${r.target_device}:${act}`;
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(r);
    }
    const nodes = [];
    for (const [nodeId, group] of grouped.entries()) {
      const device = group[0].target_device;
      const action = normAction(group[0].action);
      const devPower = resolveDevicePower(device, group, states);
      const nodePower = action === "ON" ? devPower : 0.0;

      const rWeights = {};
      let maxW = -Infinity;
      for (const r of group) {
        const w = Number(ruleWeights[r.rule_id]);
        rWeights[r.rule_id] = w;
        if (w > maxW) maxW = w;
      }
      const bonus = group.length > 1 ? cfg.aggregation_delta * Math.log(group.length) : 0.0;
      const aggWeight = maxW + bonus;
      const isSafety = group.some((r) => Boolean(r.is_safety_critical));
      const safetyBaseWeights = group.filter(
        (r) => r.is_safety_critical && r.base_weight !== undefined && r.base_weight !== null
      );
      let solverWeight = aggWeight;
      if (safetyBaseWeights.length > 0) {
        const maxScale = Math.max(
          ...safetyBaseWeights.map((r) => (r.weight_scale !== undefined ? Number(r.weight_scale) : 10.0))
        );
        solverWeight = aggWeight + maxScale * cfg.safety_boost;
      }
      const curState = states[device] ? normAction(states[device].state) : "OFF";
      nodes.push({
        node_id: nodeId,
        target_device: device,
        action,
        power_w: nodePower,
        aggregated_weight: aggWeight,
        solver_weight: solverWeight,
        rule_ids: group.map((r) => r.rule_id),
        rule_weights: rWeights,
        is_safety_critical: isSafety,
        causes_switch: curState !== action ? 1 : 0,
      });
    }
    return nodes;
  }

  function buildConflictEdgesMap(nodes) {
    const adj = new Map();
    for (const n of nodes) adj.set(n.node_id, new Set());
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const u = nodes[i];
        const v = nodes[j];
        if (conflictType(u.target_device, u.action, v.target_device, v.action)) {
          adj.get(u.node_id).add(v.node_id);
          adj.get(v.node_id).add(u.node_id);
        }
      }
    }
    return adj;
  }

  function exportRuleConflictGraph(rules, ruleWeights, selSet, rejSet, queSet) {
    const gNodes = rules.map((r) => {
      let status = "excluded";
      if (selSet.has(r.rule_id)) status = "selected";
      else if (rejSet.has(r.rule_id)) status = "conflict";
      else if (queSet.has(r.rule_id)) status = "queued";
      const act = normAction(r.action);
      const pwr =
        act === "ON"
          ? Number(
              r.power_w !== undefined && r.power_w !== null
                ? r.power_w
                : DEFAULT_DEVICE_POWERS[r.target_device] || 0.0
            )
          : 0.0;
      const w = Number(ruleWeights[r.rule_id] || 0.0);
      return {
        id: r.rule_id,
        label: `${r.rule_id}\n${r.target_device} ${act}\nW=${w.toFixed(2)}`,
        rule_id: r.rule_id,
        device: r.target_device,
        action: act,
        weight: round(w, 4),
        power_w: pwr,
        is_safety_critical: Boolean(r.is_safety_critical),
        status,
        node_group: `${r.target_device}:${act}`,
        description: r.description || "",
      };
    });
    const gEdges = [];
    for (let i = 0; i < rules.length; i++) {
      for (let j = i + 1; j < rules.length; j++) {
        const u = rules[i];
        const v = rules[j];
        const ctype = conflictType(u.target_device, u.action, v.target_device, v.action);
        if (ctype) {
          gEdges.push({
            id: `${u.rule_id}__${v.rule_id}`,
            source: u.rule_id,
            target: v.rule_id,
            conflict_type: ctype,
          });
        }
      }
    }
    return { gNodes, gEdges };
  }

  function round(val, digits) {
    const f = Math.pow(10, digits);
    return Math.round(val * f) / f;
  }

  function deviceOnCooldown(device, states, timestamp, cooldownSeconds) {
    if (!cooldownSeconds || cooldownSeconds <= 0 || !states[device]) return false;
    const lastTs = Number(states[device].last_switch_ts || 0);
    if (lastTs <= 0) return false;
    return timestamp - lastTs < cooldownSeconds;
  }

  function collectKeepOnDevices(nodes, states, rules) {
    const onNodeByDev = {};
    const offNodeByDev = {};
    for (const n of nodes) {
      if (n.action === "ON") onNodeByDev[n.target_device] = n;
      else if (n.action === "OFF") offNodeByDev[n.target_device] = n;
    }
    const keepOnPower = {};
    for (const [dev, st] of Object.entries(states)) {
      if (normAction(st.state) === "ON") {
        const p = resolveDevicePower(dev, rules, states);
        if (p > 0) keepOnPower[dev] = p;
      }
    }
    return { keepOnPower, onNodeByDev, offNodeByDev };
  }

  function retentionWeights(nodes, keepOnPower, offNodeByDev, powerBudgetW) {
    let maxNonSafe = 1.0;
    const nonSafe = nodes.filter((n) => !n.is_safety_critical);
    if (nonSafe.length > 0) {
      maxNonSafe = Math.max(...nonSafe.map((n) => n.solver_weight));
    }
    const baseRetain = maxNonSafe + 15.0;
    let totalUncontestedOn = 0.0;
    for (const [dev, p] of Object.entries(keepOnPower)) {
      if (!offNodeByDev[dev]) totalUncontestedOn += p;
    }
    const weights = {};
    for (const [dev, p] of Object.entries(keepOnPower)) {
      if (offNodeByDev[dev]) {
        weights[dev] = 0.0;
        continue;
      }
      const hasSafetyConflict = nodes.some(
        (n) => n.is_safety_critical && conflictType(dev, "ON", n.target_device, n.action) !== null
      );
      if (hasSafetyConflict) {
        weights[dev] = 0.0;
      } else if (totalUncontestedOn <= powerBudgetW) {
        weights[dev] = baseRetain;
      } else {
        weights[dev] = baseRetain - p * 1e-4;
      }
    }
    return weights;
  }

  function computeTotalActivePower(nodes, selectedNodeIds, keptOnDevices, keepOnPower) {
    const active = {};
    for (const dev of keptOnDevices) {
      active[dev] = keepOnPower[dev] || 0.0;
    }
    for (const n of nodes) {
      if (selectedNodeIds.has(n.node_id)) {
        if (n.action === "ON") active[n.target_device] = n.power_w;
        else if (n.action === "OFF") delete active[n.target_device];
      }
    }
    let sum = 0.0;
    for (const p of Object.values(active)) sum += p;
    return sum;
  }

  function classifyUnselected(rules, nodes, adj, selectedNodeIds, keptOnDevices, lockedCooldown) {
    const nodeById = {};
    for (const n of nodes) nodeById[n.node_id] = n;
    const selSet = new Set();
    const rejSet = new Set();
    const queSet = new Set();

    for (const n of nodes) {
      if (selectedNodeIds.has(n.node_id)) {
        for (const rid of n.rule_ids) selSet.add(rid);
        continue;
      }
      let hasConflict = false;
      for (const sId of selectedNodeIds) {
        if (adj.get(n.node_id).has(sId)) {
          hasConflict = true;
          break;
        }
      }
      if (!hasConflict) {
        for (const dev of keptOnDevices) {
          if (conflictType(n.target_device, n.action, dev, "ON")) {
            hasConflict = true;
            break;
          }
        }
      }
      if (hasConflict && !lockedCooldown.has(n.node_id)) {
        for (const rid of n.rule_ids) rejSet.add(rid);
      } else if (hasConflict && n.is_safety_critical) {
        for (const rid of n.rule_ids) rejSet.add(rid);
      } else if (n.power_w === 0.0 && !lockedCooldown.has(n.node_id)) {
        let higherConflict = false;
        for (const nbrId of adj.get(n.node_id)) {
          if (nodeById[nbrId].solver_weight >= n.solver_weight) {
            higherConflict = true;
            break;
          }
        }
        if (higherConflict) {
          for (const rid of n.rule_ids) rejSet.add(rid);
        } else {
          for (const rid of n.rule_ids) queSet.add(rid);
        }
      } else {
        for (const rid of n.rule_ids) queSet.add(rid);
      }
    }
    return {
      selected_rules: rules.filter((r) => selSet.has(r.rule_id)).map((r) => r.rule_id),
      rejected_by_conflict: rules.filter((r) => rejSet.has(r.rule_id)).map((r) => r.rule_id),
      queued_by_resource: rules.filter((r) => queSet.has(r.rule_id)).map((r) => r.rule_id),
    };
  }

  function buildDispatchCommands(rules, nodes, selectedNodeIds, initOnDevs, keptOnDevices) {
    const seen = new Set();
    const cmds = [];
    const nodeByRule = {};
    for (const n of nodes) {
      for (const rid of n.rule_ids) nodeByRule[rid] = n;
    }
    for (const r of rules) {
      const n = nodeByRule[r.rule_id];
      if (!n || !selectedNodeIds.has(n.node_id)) continue;
      if (!seen.has(n.target_device)) {
        seen.add(n.target_device);
        cmds.push({ target_device: n.target_device, action: n.action });
      }
    }
    for (const dev of Array.from(initOnDevs).sort()) {
      if (!keptOnDevices.has(dev) && !seen.has(dev)) {
        seen.add(dev);
        cmds.push({ target_device: dev, action: "OFF" });
      }
    }
    return cmds;
  }

  function solveFcfs(rules, states, budget) {
    const cmds = [];
    const seenActions = {};
    const selectedPairs = [];
    const simOn = {};
    for (const [dev, st] of Object.entries(states)) {
      if (normAction(st.state) === "ON") {
        simOn[dev] = resolveDevicePower(dev, rules, states);
      }
    }
    const trace = [];
    let conflictCount = 0;

    for (const r of rules) {
      const act = normAction(r.action);
      const dev = r.target_device;
      const devPower = resolveDevicePower(dev, rules, states);
      cmds.push({ target_device: dev, action: act });

      if (!seenActions[dev]) seenActions[dev] = new Set();
      let ruleConflict = false;
      for (const prevAct of seenActions[dev]) {
        if (prevAct !== act) {
          conflictCount += 1;
          ruleConflict = true;
          break;
        }
      }
      if (!ruleConflict) {
        for (const [pDev, pAct] of selectedPairs) {
          if (conflictType(dev, act, pDev, pAct)) {
            conflictCount += 1;
            ruleConflict = true;
            break;
          }
        }
      }
      seenActions[dev].add(act);
      selectedPairs.push([dev, act]);
      if (act === "ON") simOn[dev] = devPower;
      else if (act === "OFF") delete simOn[dev];

      const runningPwr = Object.values(simOn).reduce((a, b) => a + b, 0);
      trace.push({
        rule_id: r.rule_id,
        target_device: dev,
        action: act,
        running_power_w: round(runningPwr, 2),
        conflict: ruleConflict,
      });
    }

    const totalPower = Object.values(simOn).reduce((a, b) => a + b, 0);
    return {
      selected_node_ids: new Set(rules.map((r) => `${r.target_device}:${normAction(r.action)}`)),
      selected_rules: rules.map((r) => r.rule_id),
      rejected_by_conflict: [],
      queued_by_resource: [],
      dispatch_commands: cmds,
      kept_on_devices: new Set(Object.keys(simOn)),
      total_allocated_power_w: round(totalPower, 4),
      conflict_count: conflictCount,
      overload: totalPower > budget + 1e-6,
      solver_used: "fcfs_no_coordination_js",
      fcfs_trace: trace,
    };
  }

  function solveGreedy(rules, nodes, adj, budget, states, timestamp, cfg, sortMode) {
    const { keepOnPower, onNodeByDev, offNodeByDev } = collectKeepOnDevices(nodes, states, rules);
    const lockedCooldown = new Set();
    const keptOnDevices = new Set();
    const selectedNodeIds = new Set();
    let usedPower = 0.0;

    const safetyNodes = nodes
      .filter((n) => n.is_safety_critical)
      .sort((a, b) => b.solver_weight - a.solver_weight || a.power_w - b.power_w || a.node_id.localeCompare(b.node_id));

    for (const n of safetyNodes) {
      let hasEdge = false;
      for (const sId of selectedNodeIds) {
        if (adj.get(n.node_id).has(sId)) {
          hasEdge = true;
          break;
        }
      }
      if (!hasEdge && usedPower + n.power_w <= budget + 1e-9) {
        selectedNodeIds.add(n.node_id);
        usedPower += n.power_w;
      }
    }

    for (const dev of Object.keys(keepOnPower).sort()) {
      if (offNodeByDev[dev] || onNodeByDev[dev]) continue;
      let hasConflict = false;
      for (const n of nodes) {
        if (selectedNodeIds.has(n.node_id) && conflictType(dev, "ON", n.target_device, n.action)) {
          hasConflict = true;
          break;
        }
      }
      if (hasConflict) continue;
      const p = keepOnPower[dev];
      if (usedPower + p <= budget + 1e-9) {
        keptOnDevices.add(dev);
        usedPower += p;
      }
    }

    const remaining = nodes.filter(
      (n) => !selectedNodeIds.has(n.node_id) && !lockedCooldown.has(n.node_id) && !n.is_safety_critical
    );
    if (sortMode === "ratio") {
      remaining.sort((a, b) => {
        const az = a.power_w === 0 ? 0 : 1;
        const bz = b.power_w === 0 ? 0 : 1;
        if (az !== bz) return az - bz;
        const ar = a.power_w > 0 ? -(a.solver_weight / a.power_w) : -a.solver_weight;
        const br = b.power_w > 0 ? -(b.solver_weight / b.power_w) : -b.solver_weight;
        if (ar !== br) return ar - br;
        return a.power_w - b.power_w || a.node_id.localeCompare(b.node_id);
      });
    } else {
      remaining.sort(
        (a, b) => b.solver_weight - a.solver_weight || a.power_w - b.power_w || a.node_id.localeCompare(b.node_id)
      );
    }

    for (const n of remaining) {
      let conflict = false;
      for (const sId of selectedNodeIds) {
        if (adj.get(n.node_id).has(sId)) {
          conflict = true;
          break;
        }
      }
      if (conflict) continue;
      for (const dev of keptOnDevices) {
        if (dev !== n.target_device && conflictType(n.target_device, n.action, dev, "ON")) {
          conflict = true;
          break;
        }
      }
      if (conflict) continue;
      if (n.action === "OFF" && keptOnDevices.has(n.target_device)) continue;
      const inc = n.action === "ON" && keptOnDevices.has(n.target_device) ? 0.0 : n.power_w;
      if (usedPower + inc <= budget + 1e-9) {
        selectedNodeIds.add(n.node_id);
        usedPower += inc;
        if (n.action === "ON" && keepOnPower[n.target_device] !== undefined) {
          keptOnDevices.add(n.target_device);
        }
      }
    }

    const totalPower = computeTotalActivePower(nodes, selectedNodeIds, keptOnDevices, keepOnPower);
    const cls = classifyUnselected(rules, nodes, adj, selectedNodeIds, keptOnDevices, lockedCooldown);
    const cmds = buildDispatchCommands(rules, nodes, selectedNodeIds, new Set(Object.keys(keepOnPower)), keptOnDevices);
    return {
      selected_node_ids: selectedNodeIds,
      ...cls,
      dispatch_commands: cmds,
      kept_on_devices: keptOnDevices,
      total_allocated_power_w: round(totalPower, 4),
      conflict_count: 0,
      overload: totalPower > budget + 1e-6,
      solver_used: sortMode === "ratio" ? "greedy_ratio_cg_js" : "static_priority_cg_js",
      fcfs_trace: [],
    };
  }

  /** Exact branch-and-bound KCG-ILP solver over binary node + keep_on variables. */
  function solveKcgExact(rules, nodes, adj, budget, states, timestamp, cfg, enableTieBreak, enableSwitchPenalty, enableCooldown) {
    const { keepOnPower, onNodeByDev, offNodeByDev } = collectKeepOnDevices(nodes, states, rules);
    const lockedCooldown = new Set();
    if (enableCooldown && cfg.cooldown_seconds > 0) {
      for (const n of nodes) {
        if (
          n.causes_switch === 1 &&
          !n.is_safety_critical &&
          deviceOnCooldown(n.target_device, states, timestamp, cfg.cooldown_seconds)
        ) {
          lockedCooldown.add(n.node_id);
        }
      }
    }

    const retainW = retentionWeights(nodes, keepOnPower, offNodeByDev, budget);
    const eps = enableTieBreak ? cfg.power_tie_break_eps : 0.0;
    const lam = enableSwitchPenalty ? cfg.switching_penalty_lambda : 0.0;

    // Build unified binary variables: candidate nodes + auxiliary keep_on devices
    const vars = [];
    for (const n of nodes) {
      const coeff = n.solver_weight - eps * n.power_w - lam * n.causes_switch;
      vars.push({
        kind: "node",
        id: n.node_id,
        device: n.target_device,
        action: n.action,
        power: n.power_w,
        coeff,
        ub: lockedCooldown.has(n.node_id) ? 0 : 1,
        hasOffGuard: false,
      });
    }
    for (const [dev, p] of Object.entries(keepOnPower)) {
      if (!onNodeByDev[dev]) {
        vars.push({
          kind: "keep",
          id: `keep:${dev}`,
          device: dev,
          action: "ON",
          power: p,
          coeff: retainW[dev] || 0.0,
          ub: 1,
          hasOffGuard: Boolean(offNodeByDev[dev]),
        });
      }
    }

    // Conflict adjacency matrix over vars[]
    const m = vars.length;
    const conflictMat = Array.from({ length: m }, () => new Uint8Array(m));
    for (let i = 0; i < m; i++) {
      for (let j = i + 1; j < m; j++) {
        const a = vars[i];
        const b = vars[j];
        let c = false;
        if (a.kind === "node" && b.kind === "node") {
          c = adj.get(a.id).has(b.id);
        } else if (a.kind === "keep" && b.kind === "node") {
          if (a.device === b.device && b.action === "OFF") c = true;
          else if (a.device !== b.device && conflictType(a.device, "ON", b.device, b.action)) c = true;
        } else if (a.kind === "node" && b.kind === "keep") {
          if (b.device === a.device && a.action === "OFF") c = true;
          else if (b.device !== a.device && conflictType(b.device, "ON", a.device, a.action)) c = true;
        }
        if (c) {
          conflictMat[i][j] = 1;
          conflictMat[j][i] = 1;
        }
      }
    }

    // Order variables by highest positive coeff first for fast pruning
    const order = vars.map((_, idx) => idx).sort((i, j) => vars[j].coeff - vars[i].coeff);
    const suffixPos = new Float64Array(m + 1);
    for (let k = m - 1; k >= 0; k--) {
      const v = vars[order[k]];
      suffixPos[k] = suffixPos[k + 1] + (v.ub === 1 && v.coeff > 0 ? v.coeff : 0);
    }

    let bestObj = -Infinity;
    let bestPick = new Uint8Array(m);
    const curPick = new Uint8Array(m);

    function dfs(k, usedPwr, curObj) {
      if (curObj + suffixPos[k] < bestObj - 1e-11) return;
      if (k === m) {
        if (curObj > bestObj + 1e-11) {
          bestObj = curObj;
          bestPick = curPick.slice();
        }
        return;
      }
      const idx = order[k];
      const v = vars[idx];

      // Try setting var = 1
      if (v.ub === 1 && usedPwr + v.power <= budget + 1e-9) {
        let ok = true;
        for (let p = 0; p < k; p++) {
          const prevIdx = order[p];
          if (curPick[prevIdx] === 1 && conflictMat[idx][prevIdx] === 1) {
            ok = false;
            break;
          }
        }
        if (ok) {
          curPick[idx] = 1;
          dfs(k + 1, usedPwr + v.power, curObj + v.coeff);
          curPick[idx] = 0;
        }
      }
      // Try setting var = 0
      dfs(k + 1, usedPwr, curObj);
    }

    dfs(0, 0.0, 0.0);

    const selectedNodeIds = new Set();
    const keptOnDevices = new Set();
    for (let i = 0; i < m; i++) {
      if (bestPick[i] === 1) {
        if (vars[i].kind === "node") {
          selectedNodeIds.add(vars[i].id);
          if (vars[i].action === "ON" && keepOnPower[vars[i].device] !== undefined) {
            keptOnDevices.add(vars[i].device);
          }
        } else {
          keptOnDevices.add(vars[i].device);
        }
      }
    }

    const totalPower = computeTotalActivePower(nodes, selectedNodeIds, keptOnDevices, keepOnPower);
    const cls = classifyUnselected(rules, nodes, adj, selectedNodeIds, keptOnDevices, lockedCooldown);
    const cmds = buildDispatchCommands(rules, nodes, selectedNodeIds, new Set(Object.keys(keepOnPower)), keptOnDevices);
    return {
      selected_node_ids: selectedNodeIds,
      ...cls,
      dispatch_commands: cmds,
      kept_on_devices: keptOnDevices,
      total_allocated_power_w: round(totalPower, 4),
      conflict_count: 0,
      overload: totalPower > budget + 1e-6,
      solver_used: "browser_exact_kcg_ilp",
      fcfs_trace: [],
    };
  }

  function dispatchCommands(commands, currentStates, rules, timestamp, allowDuplicates) {
    const updated = deepClone(currentStates);
    const actual = [];
    let switches = 0;

    if (allowDuplicates) {
      for (const cmd of commands) {
        const dev = cmd.target_device;
        const act = normAction(cmd.action);
        const prev = updated[dev] || { state: "OFF", power_w: resolveDevicePower(dev, rules, updated), last_switch_ts: 0 };
        actual.push({ target_device: dev, action: act });
        if (normAction(prev.state) !== act) {
          switches += 1;
          prev.state = act;
          prev.last_switch_ts = timestamp;
        }
        updated[dev] = prev;
      }
      return { actual, updated, switches };
    }

    const dedup = new Map();
    for (const cmd of commands) {
      dedup.set(cmd.target_device, normAction(cmd.action));
    }
    for (const [dev, act] of dedup.entries()) {
      const prev = updated[dev] || { state: "OFF", power_w: resolveDevicePower(dev, rules, updated), last_switch_ts: 0 };
      if (normAction(prev.state) !== act) {
        actual.push({ target_device: dev, action: act });
        switches += 1;
        prev.state = act;
        prev.last_switch_ts = timestamp;
      }
      updated[dev] = prev;
    }
    return { actual, updated, switches };
  }

  class WaitingQueueManager {
    constructor() {
      this.entries = new Map();
    }
    clear() {
      this.entries.clear();
    }
    enqueue(rules, timestamp) {
      for (const r of rules) {
        if (this.entries.has(r.rule_id)) {
          const rec = this.entries.get(r.rule_id);
          rec.rule = deepClone(r);
          rec.last_updated_ts = timestamp;
        } else {
          this.entries.set(r.rule_id, { rule: deepClone(r), enter_ts: timestamp, last_updated_ts: timestamp });
        }
      }
    }
    remove(ruleIds) {
      for (const rid of ruleIds) this.entries.delete(rid);
    }
    pruneExpired(timestamp) {
      for (const [rid, rec] of this.entries.entries()) {
        const r = rec.rule;
        const expired = r.condition_active === false || (r.valid_until_ts !== undefined && r.valid_until_ts !== null && timestamp > r.valid_until_ts);
        if (expired) this.entries.delete(rid);
      }
    }
    getActiveRules(timestamp) {
      const out = [];
      for (const rec of this.entries.values()) {
        out.push([deepClone(rec.rule), Math.max(0.0, (timestamp - rec.enter_ts) / 60.0)]);
      }
      return out;
    }
    getViews(timestamp, cfg) {
      const views = [];
      for (const rec of this.entries.values()) {
        const waitMin = Math.max(0.0, (timestamp - rec.enter_ts) / 60.0);
        const u = computeUrgency(rec.rule);
        const f = computeAging(waitMin, cfg.kappa);
        const w = computeRuleWeight(rec.rule, waitMin, cfg, false);
        views.push({
          rule: deepClone(rec.rule),
          enter_ts: rec.enter_ts,
          wait_minutes: round(waitMin, 2),
          urgency: round(u, 4),
          aging_factor: round(f, 4),
          current_weight: round(w, 4),
        });
      }
      views.sort((a, b) => b.current_weight - a.current_weight || a.enter_ts - b.enter_ts || a.rule.rule_id.localeCompare(b.rule.rule_id));
      return views;
    }
  }

  class CoordinationEngineJS {
    constructor(cfg) {
      this.cfg = cfg || makeConfig("proposed");
      this.queue = new WaitingQueueManager();
      this.lastTimestamp = null;
    }
    reset() {
      this.queue.clear();
      this.lastTimestamp = null;
    }
    coordinate(req, method, useInternalQueue, externalWait) {
      const t0 = typeof performance !== "undefined" ? performance.now() : Date.now();
      const ts = req.timestamp;
      const budget = Number(req.power_budget_w);
      const states = deepClone(req.current_device_states || {});

      for (const r of req.triggered_rules || []) {
        if (!states[r.target_device]) {
          states[r.target_device] = {
            state: "OFF",
            power_w: resolveDevicePower(r.target_device, req.triggered_rules, states),
            last_switch_ts: 0,
          };
        }
      }

      const merged = new Map();
      const waitMap = {};
      if (method === "proposed" && useInternalQueue) {
        if (this.lastTimestamp !== null && ts < this.lastTimestamp) this.queue.clear();
        this.lastTimestamp = ts;
        this.queue.pruneExpired(ts);
        for (const [qr, wmin] of this.queue.getActiveRules(ts)) {
          merged.set(qr.rule_id, qr);
          waitMap[qr.rule_id] = wmin;
        }
      }
      for (const r of req.triggered_rules || []) {
        merged.set(r.rule_id, deepClone(r));
        if (waitMap[r.rule_id] === undefined) {
          waitMap[r.rule_id] = externalWait && externalWait[r.rule_id] !== undefined ? externalWait[r.rule_id] : 0.0;
        }
      }
      if (externalWait) {
        for (const [rid, wmin] of Object.entries(externalWait)) {
          if (merged.has(rid)) waitMap[rid] = Math.max(waitMap[rid] || 0.0, wmin);
        }
      }

      const allRules = Array.from(merged.values());
      const staticOnly = method === "static_priority" || method === "greedy_ratio" || method === "static_ilp";
      const ruleWeights = {};
      for (const r of allRules) {
        ruleWeights[r.rule_id] = computeRuleWeight(r, staticOnly ? 0.0 : waitMap[r.rule_id] || 0.0, this.cfg, staticOnly);
      }

      let sol;
      let disp;
      if (method === "fcfs") {
        sol = solveFcfs(allRules, states, budget);
        disp = dispatchCommands(sol.dispatch_commands, states, allRules, ts, true);
      } else {
        const nodes = aggregateDeviceActions(allRules, ruleWeights, states, this.cfg);
        const adj = buildConflictEdgesMap(nodes);
        if (method === "static_priority") {
          sol = solveGreedy(allRules, nodes, adj, budget, states, ts, this.cfg, "weight");
        } else if (method === "greedy_ratio") {
          sol = solveGreedy(allRules, nodes, adj, budget, states, ts, this.cfg, "ratio");
        } else if (method === "static_ilp") {
          sol = solveKcgExact(allRules, nodes, adj, budget, states, ts, this.cfg, false, false, false);
        } else {
          sol = solveKcgExact(allRules, nodes, adj, budget, states, ts, this.cfg, true, true, true);
        }
        disp = dispatchCommands(sol.dispatch_commands, states, allRules, ts, false);
        if (method === "proposed" && useInternalQueue) {
          this.queue.remove(sol.selected_rules);
          this.queue.remove(sol.rejected_by_conflict);
          this.queue.enqueue(sol.queued_by_resource.map((rid) => merged.get(rid)), ts);
        }
      }

      const t1 = typeof performance !== "undefined" ? performance.now() : Date.now();
      const selSet = new Set(sol.selected_rules);
      const rejSet = new Set(sol.rejected_by_conflict);
      const queSet = new Set(sol.queued_by_resource);
      const selectedTotalWeight = round(
        sol.selected_rules.reduce((acc, rid) => acc + Number(ruleWeights[rid] || 0.0), 0.0),
        4
      );
      const { gNodes, gEdges } = exportRuleConflictGraph(allRules, ruleWeights, selSet, rejSet, queSet);
      const waitingQueue = method === "proposed" && useInternalQueue ? this.queue.getViews(ts, this.cfg) : [];
      const roundedWeights = {};
      for (const [k, v] of Object.entries(ruleWeights)) roundedWeights[k] = round(v, 4);

      return {
        decision_latency_ms: round(Math.max(0.05, t1 - t0), 3),
        total_allocated_power_w: sol.total_allocated_power_w,
        selected_rules: sol.selected_rules,
        rejected_by_conflict: sol.rejected_by_conflict,
        queued_by_resource: sol.queued_by_resource,
        dispatch_commands: sol.dispatch_commands,
        selected_total_weight: selectedTotalWeight,
        rule_weights: roundedWeights,
        updated_device_states: disp.updated,
        actual_dispatched_commands: disp.actual,
        raw_command_count: allRules.length,
        state_switches: disp.switches,
        conflict_count: sol.conflict_count,
        overload: sol.overload,
        waiting_queue: waitingQueue,
        graph_nodes: gNodes,
        graph_edges: gEdges,
        solver_used: sol.solver_used,
        fcfs_trace: sol.fcfs_trace,
      };
    }
  }

  /* ==================== Scenarios 1–5 (Exact Mirrors of simulator/scenarios.py) ==================== */
  function makeClassroomDeviceStates(onDevices, timestamp) {
    const active = new Set(onDevices || []);
    const lastTs = timestamp > 600 ? timestamp - 600 : 0;
    const out = {};
    for (const d of ["AC", "Ventilation", "Dehumidifier", "Lamp", "WaterHeater"]) {
      out[d] = { state: active.has(d) ? "ON" : "OFF", power_w: DEFAULT_DEVICE_POWERS[d], last_switch_ts: lastTs };
    }
    return out;
  }

  function scenario1(timestamp, temperatureC, humidityPct, powerBudgetW) {
    const states = makeClassroomDeviceStates(["AC"], timestamp);
    const rules = [
      { rule_id: "R1", target_device: "AC", action: "ON", power_w: 1500.0, base_priority: 0.65, base_weight: 5.0, sensor_value: temperatureC, threshold: 30.0, max_deviation: 10.0, reference_urgency: 0.2, weight_scale: 10.0, is_safety_critical: false, condition_active: temperatureC >= 30.0, description: `溫度偏高 (${Number(temperatureC).toFixed(1)}°C > 30°C) → 開啟冷氣` },
      { rule_id: "R2", target_device: "AC", action: "OFF", power_w: 1500.0, base_priority: 0.55, base_weight: 4.0, is_boolean_sensor: true, sensor_value: 0.0, threshold: 1.0, max_deviation: 1.0, is_safety_critical: false, description: "PIR 偵測教室無人 → 關閉冷氣節能" },
      { rule_id: "R3", target_device: "AC", action: "OFF", power_w: 1500.0, base_priority: 1.0, base_weight: 8.0, sensor_value: 3200.0, threshold: powerBudgetW, max_deviation: 1000.0, reference_urgency: 0.2, weight_scale: 10.0, is_safety_critical: true, description: `用電超過上限 (${Math.round(powerBudgetW)} W) → 安全強制關閉冷氣` },
      { rule_id: "R4", target_device: "AC", action: "ON", power_w: 1500.0, base_priority: 0.7, base_weight: 7.0, sensor_value: humidityPct, threshold: 70.0, max_deviation: 30.0, reference_urgency: 0.5, weight_scale: 10.0, is_safety_critical: false, description: `濕度過高 (${Math.round(humidityPct)}% > 70%) → 開啟冷氣除濕` },
      { rule_id: "R5", target_device: "Lamp", action: "ON", power_w: 300.0, base_priority: 0.6, base_weight: 3.0, is_boolean_sensor: true, sensor_value: 1.0, threshold: 0.5, max_deviation: 1.0, is_safety_critical: false, description: "教室照度不足 → 開啟照明" },
    ];
    return { states, rules, budget: Number(powerBudgetW), externalWait: null };
  }

  function scenario2(timestamp, powerBudgetW, temperatureC) {
    const states = makeClassroomDeviceStates([], timestamp);
    const r1Active = temperatureC >= 26.0;
    let rules = [
      { rule_id: "R1", target_device: "AC", action: "ON", power_w: 1500.0, base_priority: 0.8, base_weight: 9.0, sensor_value: Math.max(26.0, temperatureC), threshold: 26.0, max_deviation: 10.0, reference_urgency: 0.7, weight_scale: 10.0, is_safety_critical: false, condition_active: r1Active, description: `室內高溫 (${Number(temperatureC).toFixed(1)}°C) → 開啟冷氣 (1,500 W)` },
      { rule_id: "R2", target_device: "Ventilation", action: "ON", power_w: 500.0, base_priority: 0.85, base_weight: 8.0, sensor_value: 1100.0, threshold: 800.0, max_deviation: 600.0, reference_urgency: 0.5, weight_scale: 10.0, is_safety_critical: false, description: "CO₂ 濃度偏高 (1,100 ppm) → 開啟換氣扇 (500 W)" },
      { rule_id: "R3", target_device: "Dehumidifier", action: "ON", power_w: 800.0, base_priority: 0.65, base_weight: 6.0, sensor_value: 78.0, threshold: 65.0, max_deviation: 26.0, reference_urgency: 0.5, weight_scale: 10.0, is_safety_critical: false, description: "相對濕度過高 (78%) → 開啟除濕機 (800 W)" },
      { rule_id: "R4", target_device: "Lamp", action: "ON", power_w: 300.0, base_priority: 0.6, base_weight: 7.0, is_boolean_sensor: true, sensor_value: 1.0, threshold: 0.5, max_deviation: 1.0, is_safety_critical: false, description: "上課有人且照度不足 → 開啟照明 (300 W)" },
      { rule_id: "R5", target_device: "WaterHeater", action: "ON", power_w: 1200.0, base_priority: 0.35, base_weight: 3.0, sensor_value: 48.0, threshold: 55.0, max_deviation: 20.0, reference_urgency: 0.35, weight_scale: 10.0, is_safety_critical: false, description: "飲水/熱水溫度偏低 (48°C) → 開啟熱水器 (1,200 W)" },
    ];
    if (!r1Active) rules = rules.filter((r) => r.rule_id !== "R1");
    return { states, rules, budget: Number(powerBudgetW), externalWait: null };
  }

  function scenario3(timestamp, powerBudgetW, temperatureC) {
    const states = makeClassroomDeviceStates([], timestamp);
    const lastTs = timestamp > 600 ? timestamp - 600 : 0;
    states.Heater = { state: "OFF", power_w: DEFAULT_DEVICE_POWERS.Heater, last_switch_ts: lastTs };
    states.Window = { state: "CLOSE", power_w: DEFAULT_DEVICE_POWERS.Window, last_switch_ts: lastTs };
    const rules = [
      { rule_id: "R1", target_device: "AC", action: "ON", power_w: 1500.0, base_priority: 0.75, base_weight: 8.0, sensor_value: temperatureC, threshold: 26.0, max_deviation: 10.0, reference_urgency: 0.8, weight_scale: 10.0, is_safety_critical: false, condition_active: temperatureC >= 26.0, description: `室內高溫 (${Number(temperatureC).toFixed(1)}°C) → 開啟冷氣 (1,500 W)` },
      { rule_id: "R2", target_device: "AC", action: "ON", power_w: 1500.0, base_priority: 0.68, base_weight: 7.0, sensor_value: 85.0, threshold: 70.0, max_deviation: 30.0, reference_urgency: 0.5, weight_scale: 10.0, is_safety_critical: false, description: "濕度過高 (85%) → 同樣要求開啟冷氣 (聚合後僅計 1 次 1,500 W)" },
      { rule_id: "R3", target_device: "Window", action: "OPEN", power_w: 0.0, base_priority: 0.55, base_weight: 5.0, is_boolean_sensor: true, is_safety_critical: false, description: "自然通風排程 → 開窗 (0 W，與冷氣/暖氣語意衝突)" },
      { rule_id: "R4", target_device: "Heater", action: "ON", power_w: 1500.0, base_priority: 0.5, base_weight: 4.0, is_boolean_sensor: true, is_safety_critical: false, description: "誤觸發情境 → 開啟暖氣 (1,500 W，與冷氣/開窗語意衝突)" },
      { rule_id: "R5", target_device: "Lamp", action: "ON", power_w: 300.0, base_priority: 0.6, base_weight: 6.0, is_boolean_sensor: true, is_safety_critical: false, description: "教室照度不足 → 開啟照明 (300 W)" },
    ];
    return { states, rules, budget: Number(powerBudgetW), externalWait: null };
  }

  function scenario4(timestamp, waitMinutes, powerBudgetW) {
    const states = makeClassroomDeviceStates(["AC", "Ventilation", "Lamp"], timestamp);
    const rules = [
      { rule_id: "R_SAFE", target_device: "AC", action: "OFF", power_w: 1500.0, base_priority: 1.0, sensor_value: 3400.0, threshold: powerBudgetW, max_deviation: 1000.0, is_safety_critical: true, description: `用電超限 (${Math.round(powerBudgetW)} W) → 安全強制關閉冷氣 (M_safe=+5.0)` },
      { rule_id: "R1_AGED", target_device: "AC", action: "ON", power_w: 1500.0, base_priority: 0.75, sensor_value: 36.0, threshold: 26.0, max_deviation: 10.0, is_safety_critical: false, description: `高溫冷氣請求（已等待 ${Math.round(waitMinutes)} 分鐘，F≈0.998）` },
      { rule_id: "R5_AGED", target_device: "WaterHeater", action: "ON", power_w: 1200.0, base_priority: 0.35, sensor_value: 45.0, threshold: 55.0, max_deviation: 20.0, is_safety_critical: false, description: `熱水器請求（已等待 ${Math.round(waitMinutes)} 分鐘，F≈0.998）` },
      { rule_id: "R4", target_device: "Lamp", action: "ON", power_w: 300.0, base_priority: 0.6, is_boolean_sensor: true, is_safety_critical: false, description: "教室照度不足 → 維持照明 (300 W)" },
    ];
    return { states, rules, budget: Number(powerBudgetW), externalWait: { R1_AGED: waitMinutes, R5_AGED: waitMinutes } };
  }

  function scenario5Steps(timestamp, powerBudgetW) {
    const states = makeClassroomDeviceStates([], timestamp);
    const profile = [
      [0, 26.8, false, "門檻上方微熱 (26.8°C)"],
      [60, 26.2, false, "冷氣吹降抖動 (26.2°C)"],
      [120, 26.9, false, "門檻上方回彈 (26.9°C)"],
      [180, 26.1, false, "雜訊跌破門檻 (26.1°C)"],
      [240, 26.7, false, "門檻上方回彈 (26.7°C)"],
      [270, 26.8, true, "突發 3,350 W 安全過載！"],
    ];
    const steps = profile.map(([offsetS, tempC, isOverload, note], idx) => {
      const rules = [];
      if (tempC > 26.5) {
        rules.push({ rule_id: "R_AC_ON", target_device: "AC", action: "ON", power_w: 1500.0, base_priority: 0.72, sensor_value: tempC, threshold: 26.5, max_deviation: 8.0, is_safety_critical: false, description: `${Number(tempC).toFixed(1)}°C > 26.5°C → 開冷氣` });
      } else {
        rules.push({ rule_id: "R_AC_OFF", target_device: "AC", action: "OFF", power_w: 1500.0, base_priority: 0.68, sensor_value: tempC, threshold: 26.5, max_deviation: 6.0, is_safety_critical: false, description: `${Number(tempC).toFixed(1)}°C ≤ 26.5°C → 關冷氣` });
      }
      if (isOverload) {
        rules.push({ rule_id: "R_SAFE", target_device: "AC", action: "OFF", power_w: 1500.0, base_priority: 1.0, sensor_value: 3350.0, threshold: powerBudgetW, max_deviation: 1000.0, is_safety_critical: true, description: "用電突發超限 3,350 W → 安全破鎖關冷氣" });
      }
      return { step: idx + 1, offset_s: offsetS, timestamp: timestamp + offsetS, temp_c: tempC, overload_event: isOverload, note, rules };
    });
    return { states, steps, budget: Number(powerBudgetW) };
  }

  function buildMethodComparison(states, rules, budget, timestamp, externalWait) {
    const raw = {};
    for (const m of VALID_MODES) {
      const eng = new CoordinationEngineJS(makeConfig(m));
      raw[m] = eng.coordinate(
        { timestamp, power_budget_w: budget, current_device_states: states, triggered_rules: rules },
        m,
        false,
        m === "proposed" ? externalWait : null
      );
    }
    const propPower = raw.proposed.total_allocated_power_w;
    const propWeight = raw.proposed.selected_total_weight;
    const propSelSet = new Set(raw.proposed.selected_rules);

    return VALID_MODES.map((m) => {
      const r = raw[m];
      let note = "最佳平衡解";
      if (r.conflict_count > 0) note = `衝突 ${r.conflict_count} 次`;
      else if (r.overload) note = `過載 +${Math.round(r.total_allocated_power_w - budget)} W`;
      else if (m !== "proposed") {
        const sameSel = r.selected_rules.length === propSelSet.size && r.selected_rules.every((id) => propSelSet.has(id));
        if (r.selected_total_weight + 1e-6 < propWeight) note = `權重較低 (${r.selected_total_weight.toFixed(1)})`;
        else if (r.total_allocated_power_w > propPower + 1e-6) note = `多耗電 +${Math.round(r.total_allocated_power_w - propPower)} W`;
        else if (sameSel) note = "同選中集合";
        else note = "次優權衡";
      }
      return {
        method: m,
        label: MODE_LABELS[m],
        selected_rules: r.selected_rules,
        queued_rules: r.queued_by_resource,
        rejected_by_conflict: r.rejected_by_conflict,
        selected_weight: round(r.selected_total_weight, 2),
        power_w: round(r.total_allocated_power_w, 1),
        overload: Boolean(r.overload),
        conflict_count: r.conflict_count,
        http_commands: r.dispatch_commands.length,
        latency_ms: r.decision_latency_ms,
        highlight_note: note,
      };
    });
  }

  function runThrashingSimulation(timestamp, powerBudgetW) {
    const { states: initStates, steps, budget } = scenario5Steps(timestamp, powerBudgetW);
    const tracked = ["fcfs", "static_ilp", "proposed"];
    const engines = {};
    const curStates = {};
    const switches = {};
    const lastOut = {};
    for (const m of tracked) {
      engines[m] = new CoordinationEngineJS(makeConfig(m));
      curStates[m] = deepClone(initStates);
      switches[m] = 0;
    }
    const timeline = [];
    for (const st of steps) {
      const row = { step: st.step, offset_s: st.offset_s, temp_c: st.temp_c, overload_event: st.overload_event, note: st.note, methods: {} };
      for (const m of tracked) {
        const res = engines[m].coordinate(
          { timestamp: st.timestamp, power_budget_w: budget, current_device_states: curStates[m], triggered_rules: st.rules },
          m,
          false,
          null
        );
        curStates[m] = res.updated_device_states;
        switches[m] += res.state_switches;
        const acState = normAction(res.updated_device_states.AC.state);
        let statusTag = "HOLD";
        if (st.overload_event && acState === "OFF") statusTag = "SAFE OVERRIDE";
        else if (m === "proposed" && res.queued_by_resource.length > 0 && res.selected_rules.length === 0) statusTag = "LOCKED";
        else if (res.state_switches > 0) statusTag = "SWITCH";

        row.methods[m] = {
          ac_state: acState,
          switched: res.state_switches > 0,
          power_w: round(res.total_allocated_power_w, 1),
          status_tag: statusTag,
          selected_rules: res.selected_rules,
          queued_rules: res.queued_by_resource,
        };
        lastOut[m] = [res, curStates[m]];
      }
      timeline.push(row);
    }
    return {
      payload: { cooldown_seconds: 300, switching_penalty_lambda: 0.05, threshold_c: 26.5, summary_switches: switches, timeline },
      lastOut,
    };
  }

  class StaticDemoSession {
    constructor() {
      this.engine = new CoordinationEngineJS(makeConfig("proposed"));
      this.timestamp = 1733804254;
      this.mode = "proposed";
      this.power_budget_w = 3000.0;
      this.temperature_c = 33.0;
      this.humidity_pct = 85.0;
      this.mock_om2m = true;
      this.active_scenario = null;
      this.device_states = makeClassroomDeviceStates([], this.timestamp);
      this.last_result = null;
      this.http_log = [];
      this.raw_http_count = 0;
      this.dispatched_http_count = 0;
      this.virtual_elapsed_min = 0;
      this.method_comparison = [];
      this.thrashing_comparison = null;
      this.manual_override = false;
      this.manual_feedback = null;
      this.scenario_rules = [];
      this.scenario_external_wait = null;
      this.manual_rules = {};
    }

    reset() {
      this.engine.reset();
      this.timestamp = 1733804254;
      this.virtual_elapsed_min = 0;
      this.active_scenario = null;
      this.last_result = null;
      this.http_log = [];
      this.raw_http_count = 0;
      this.dispatched_http_count = 0;
      this.method_comparison = [];
      this.thrashing_comparison = null;
      this.manual_override = false;
      this.manual_feedback = null;
      this.scenario_rules = [];
      this.scenario_external_wait = null;
      this.manual_rules = {};
      this.device_states = makeClassroomDeviceStates([], this.timestamp);
      return this.snapshot();
    }

    logCommands(cmds) {
      for (const cmd of cmds || []) {
        this.http_log.unshift({
          ts: this.timestamp,
          method: "POST",
          url: `/~/in-cse/in-name/Actuators/${cmd.target_device}/DATA`,
          device: cmd.target_device,
          action: cmd.action,
          mode: "MOCK",
          status: "201 Created (Browser Simulation)",
        });
      }
      this.http_log = this.http_log.slice(0, 60);
    }

    runScenario(scenarioId, params) {
      const p = params || {};
      if (p.mode && VALID_MODES.includes(p.mode)) this.mode = p.mode;
      if (p.power_budget_w !== undefined && p.power_budget_w !== null) this.power_budget_w = Number(p.power_budget_w);
      if (p.temperature_c !== undefined && p.temperature_c !== null) this.temperature_c = Number(p.temperature_c);

      this.engine = new CoordinationEngineJS(makeConfig(this.mode));
      this.virtual_elapsed_min = 0;
      this.thrashing_comparison = null;
      this.manual_override = false;
      this.manual_feedback = null;
      this.scenario_rules = [];
      this.scenario_external_wait = null;
      this.manual_rules = {};

      let pack;
      const sid = String(scenarioId);
      if (sid === "1" || sid === "a") {
        this.temperature_c = p.temperature_c !== undefined && p.temperature_c !== null ? Number(p.temperature_c) : 32.0;
        pack = scenario1(this.timestamp, this.temperature_c, this.humidity_pct, this.power_budget_w);
        this.active_scenario = "1";
      } else if (sid === "2" || sid === "b") {
        this.temperature_c = p.temperature_c !== undefined && p.temperature_c !== null ? Number(p.temperature_c) : 33.0;
        pack = scenario2(this.timestamp, this.power_budget_w, this.temperature_c);
        this.active_scenario = "2";
      } else if (sid === "3") {
        this.temperature_c = p.temperature_c !== undefined && p.temperature_c !== null ? Number(p.temperature_c) : 34.0;
        this.power_budget_w = p.power_budget_w !== undefined && p.power_budget_w !== null ? Number(p.power_budget_w) : 2000.0;
        pack = scenario3(this.timestamp, this.power_budget_w, this.temperature_c);
        this.active_scenario = "3";
      } else if (sid === "4") {
        this.power_budget_w = p.power_budget_w !== undefined && p.power_budget_w !== null ? Number(p.power_budget_w) : 3000.0;
        pack = scenario4(this.timestamp, 60.0, this.power_budget_w);
        this.virtual_elapsed_min = 60;
        this.active_scenario = "4";
      } else if (sid === "5") {
        this.power_budget_w = p.power_budget_w !== undefined && p.power_budget_w !== null ? Number(p.power_budget_w) : 3000.0;
        this.active_scenario = "5";
        const { payload, lastOut } = runThrashingSimulation(this.timestamp, this.power_budget_w);
        this.thrashing_comparison = payload;
        const displayKey = lastOut[this.mode] ? this.mode : "proposed";
        const [res, updStates] = lastOut[displayKey];
        this.device_states = updStates;
        this.last_result = res;
        const s5Pack = scenario5Steps(this.timestamp, this.power_budget_w);
        this.scenario_rules = s5Pack.steps.length > 0 ? deepClone(s5Pack.steps[s5Pack.steps.length - 1].rules) : [];
        this.scenario_external_wait = null;
        this.raw_http_count = payload.timeline.length;
        this.dispatched_http_count = payload.summary_switches[displayKey] || 0;
        this.method_comparison = [
          { method: "fcfs", label: MODE_LABELS.fcfs, selected_rules: ["R_AC_ON", "R_SAFE"], queued_rules: [], rejected_by_conflict: [], selected_weight: lastOut.fcfs[0].selected_total_weight, power_w: lastOut.fcfs[0].total_allocated_power_w, overload: lastOut.fcfs[0].overload, conflict_count: lastOut.fcfs[0].conflict_count, http_commands: payload.summary_switches.fcfs, latency_ms: lastOut.fcfs[0].decision_latency_ms, highlight_note: `抖動切換 ${payload.summary_switches.fcfs} 次` },
          { method: "static_ilp", label: MODE_LABELS.static_ilp, selected_rules: lastOut.static_ilp[0].selected_rules, queued_rules: lastOut.static_ilp[0].queued_by_resource, rejected_by_conflict: lastOut.static_ilp[0].rejected_by_conflict, selected_weight: round(lastOut.static_ilp[0].selected_total_weight, 2), power_w: lastOut.static_ilp[0].total_allocated_power_w, overload: lastOut.static_ilp[0].overload, conflict_count: 0, http_commands: payload.summary_switches.static_ilp, latency_ms: lastOut.static_ilp[0].decision_latency_ms, highlight_note: `抖動切換 ${payload.summary_switches.static_ilp} 次` },
          { method: "proposed", label: MODE_LABELS.proposed, selected_rules: lastOut.proposed[0].selected_rules, queued_rules: lastOut.proposed[0].queued_by_resource, rejected_by_conflict: lastOut.proposed[0].rejected_by_conflict, selected_weight: round(lastOut.proposed[0].selected_total_weight, 2), power_w: lastOut.proposed[0].total_allocated_power_w, overload: lastOut.proposed[0].overload, conflict_count: 0, http_commands: payload.summary_switches.proposed, latency_ms: lastOut.proposed[0].decision_latency_ms, highlight_note: `僅 ${payload.summary_switches.proposed} 次（含安全破鎖）` },
        ];
        this.logCommands(res.dispatch_commands);
        return this.snapshot();
      } else {
        throw new Error(`Unknown scenario_id: ${scenarioId}`);
      }

      const res = this.engine.coordinate(
        { timestamp: this.timestamp, power_budget_w: pack.budget, current_device_states: pack.states, triggered_rules: pack.rules },
        this.mode,
        this.mode === "proposed",
        this.mode === "proposed" ? pack.externalWait : null
      );
      this.device_states = res.updated_device_states;
      this.last_result = res;
      this.scenario_rules = deepClone(pack.rules);
      this.scenario_external_wait = pack.externalWait ? Object.assign({}, pack.externalWait) : null;
      this.method_comparison = buildMethodComparison(pack.states, pack.rules, pack.budget, this.timestamp, pack.externalWait);
      this.raw_http_count = res.raw_command_count;
      this.dispatched_http_count = res.dispatch_commands.length;
      this.logCommands(res.dispatch_commands);
      return this.snapshot();
    }

    fastForward(minutes) {
      const prevRes = this.last_result;
      const mins = Number(minutes || 5);
      this.timestamp += mins * 60;
      this.virtual_elapsed_min += mins;
      const res = this.engine.coordinate(
        { timestamp: this.timestamp, power_budget_w: this.power_budget_w, current_device_states: this.device_states, triggered_rules: [] },
        "proposed",
        true,
        null
      );
      this.device_states = res.updated_device_states;
      if (prevRes && res.selected_rules.length === 0 && res.waiting_queue.length > 0) {
        const qMap = {};
        for (const qv of res.waiting_queue) qMap[qv.rule.rule_id] = qv;
        const updNodes = prevRes.graph_nodes.map((node) => {
          const nc = Object.assign({}, node);
          if (qMap[nc.rule_id]) {
            const qv = qMap[nc.rule_id];
            nc.weight = qv.current_weight;
            nc.label = `${nc.rule_id}\n${qv.rule.target_device} ${normAction(qv.rule.action)}\nW=${qv.current_weight.toFixed(2)}`;
            nc.status = "queued";
          }
          return nc;
        });
        res.selected_rules = prevRes.selected_rules.slice();
        res.selected_total_weight = prevRes.selected_total_weight;
        res.graph_nodes = updNodes;
        res.graph_edges = prevRes.graph_edges.slice();
      }
      this.last_result = res;
      if (res.actual_dispatched_commands.length > 0) {
        this.dispatched_http_count += res.actual_dispatched_commands.length;
        this.logCommands(res.actual_dispatched_commands);
      }
      return this.snapshot();
    }

    releaseDevice(device) {
      const dev = device || "AC";
      if (!this.device_states[dev]) {
        this.device_states[dev] = { state: "OFF", power_w: DEFAULT_DEVICE_POWERS[dev] || 0.0, last_switch_ts: this.timestamp };
      }
      const prevState = normAction(this.device_states[dev].state);
      this.device_states[dev].state = "OFF";
      this.device_states[dev].last_switch_ts = this.timestamp;
      if (prevState === "ON") this.logCommands([{ target_device: dev, action: "OFF" }]);

      const res = this.engine.coordinate(
        { timestamp: this.timestamp, power_budget_w: this.power_budget_w, current_device_states: this.device_states, triggered_rules: [] },
        "proposed",
        true,
        null
      );
      this.device_states = res.updated_device_states;
      this.last_result = res;
      if (res.actual_dispatched_commands.length > 0) {
        this.dispatched_http_count += res.actual_dispatched_commands.length;
        this.logCommands(res.actual_dispatched_commands);
      }
      return this.snapshot();
    }

    buildScenarioManualGraph(states, extraRules, explicitConflicts, explicitQueued, ruleWeights, waitingQueue) {
      const baseWeights = Object.assign({}, (this.last_result && this.last_result.rule_weights) || {}, ruleWeights || {});
      const qMap = {};
      for (const qv of waitingQueue || []) {
        qMap[qv.rule.rule_id] = Number(qv.current_weight || 0);
        baseWeights[qv.rule.rule_id] = qMap[qv.rule.rule_id];
      }
      const combined = [];
      const seen = new Set();
      for (const r of [...this.scenario_rules, ...Object.values(this.manual_rules || {}), ...(extraRules || [])]) {
        if (!seen.has(r.rule_id)) {
          combined.push(r);
          seen.add(r.rule_id);
        }
      }
      for (const qv of waitingQueue || []) {
        if (!seen.has(qv.rule.rule_id)) {
          combined.push(qv.rule);
          seen.add(qv.rule.rule_id);
        }
      }
      const activePairs = [];
      for (const [d, st] of Object.entries(states || {})) {
        const a = normAction(st.state);
        if (a === "ON" || a === "OPEN") activePairs.push([d, a]);
      }
      const expC = new Set(explicitConflicts || []);
      const expQ = new Set(explicitQueued || []);
      const sel = new Set();
      const rej = new Set();
      const que = new Set();
      // Pass 1: classify explicitly conflicted, queued, and currently active rules
      for (const r of combined) {
        const rid = r.rule_id;
        const act = normAction(r.action);
        const cur = states[r.target_device] ? normAction(states[r.target_device].state) : (r.target_device === "Window" ? "CLOSE" : "OFF");
        if (expC.has(rid)) rej.add(rid);
        else if (expQ.has(rid) || qMap[rid] !== undefined) que.add(rid);
        else if (cur === act) sel.add(rid);
      }
      // Pass 2: mark remaining inactive rules as conflict if opposed by any active device or selected manual override
      for (const r of combined) {
        const rid = r.rule_id;
        if (sel.has(rid) || rej.has(rid) || que.has(rid)) continue;
        const act = normAction(r.action);
        const hasConf =
          activePairs.some(([od, oa]) => !(od === r.target_device && oa === act) && Boolean(conflictType(r.target_device, act, od, oa))) ||
          Object.values(this.manual_rules || {}).some((mr) => sel.has(mr.rule_id) && mr.rule_id !== rid && Boolean(conflictType(r.target_device, act, mr.target_device, normAction(mr.action))));
        if (hasConf) rej.add(rid);
      }
      return exportRuleConflictGraph(combined, baseWeights, sel, rej, que);
    }

    buildManualGraph(states, extraRules, selectedIds, rejectedIds, queuedIds, ruleWeights, waitingQueue) {
      if (this.scenario_rules && this.scenario_rules.length > 0) {
        return this.buildScenarioManualGraph(states, extraRules, rejectedIds, queuedIds, ruleWeights, waitingQueue);
      }
      const DEVICE_ZH = {
        AC: "冷氣 AC",
        Ventilation: "換氣 Ventilation",
        Dehumidifier: "除濕機 Dehum.",
        Lamp: "照明 Lamp",
        WaterHeater: "熱水器 Heater",
        Window: "窗戶 Window",
        Heater: "暖氣 SpaceHeat",
      };
      const graphRules = [];
      const weights = Object.assign({}, ruleWeights || {});
      const sel = new Set(selectedIds || []);
      const rej = new Set(rejectedIds || []);
      const que = new Set(queuedIds || []);
      const seen = new Set();
      const covered = new Set((extraRules || []).filter((r) => sel.has(r.rule_id)).map((r) => r.target_device));

      for (const [dev, st] of Object.entries(states || {})) {
        const act = normAction(st.state);
        if ((act === "ON" || act === "OPEN") && !covered.has(dev)) {
          const rid = `ACTIVE_${dev.toUpperCase()}`;
          const pwr = act === "ON" ? Math.round(st.power_w || 0) : 0;
          graphRules.push({
            rule_id: rid,
            target_device: dev,
            action: act,
            power_w: st.power_w || 0,
            base_priority: 0.8,
            is_boolean_sensor: true,
            description: `現行運行中：${DEVICE_ZH[dev] || dev} ${act} (${pwr.toLocaleString("en-US")} W)`,
          });
          weights[rid] = 1.0;
          sel.add(rid);
          seen.add(rid);
        }
      }
      for (const r of extraRules || []) {
        if (!seen.has(r.rule_id)) {
          graphRules.push(r);
          seen.add(r.rule_id);
        }
      }
      for (const qv of waitingQueue || []) {
        const qr = qv.rule;
        if (!seen.has(qr.rule_id)) {
          graphRules.push(qr);
          weights[qr.rule_id] = Number(qv.current_weight || 0);
          que.add(qr.rule_id);
          seen.add(qr.rule_id);
        }
      }
      return exportRuleConflictGraph(graphRules, weights, sel, rej, que);
    }

    activePowerFromStates(states) {
      let sum = 0.0;
      for (const st of Object.values(states || {})) {
        if (normAction(st.state) === "ON") sum += Number(st.power_w || 0.0);
      }
      return sum;
    }

    toggleDevice(device, targetState) {
      const DEVICE_ZH = {
        AC: "冷氣 AC",
        Ventilation: "換氣 Ventilation",
        Dehumidifier: "除濕機 Dehum.",
        Lamp: "照明 Lamp",
        WaterHeater: "熱水器 Heater",
        Window: "窗戶 Window",
        Heater: "暖氣 SpaceHeat",
      };
      const dev = String(device || "").trim();
      if (!(dev in DEFAULT_DEVICE_POWERS) && !(dev in this.device_states)) {
        throw new Error(`Unknown device: ${dev}`);
      }
      if (!(dev in this.device_states)) {
        this.device_states[dev] = {
          state: dev === "Window" ? "CLOSE" : "OFF",
          power_w: DEFAULT_DEVICE_POWERS[dev] || 0.0,
          last_switch_ts: 0,
        };
      }
      const curState = normAction(this.device_states[dev].state);
      const tgt = targetState
        ? normAction(targetState)
        : dev === "Window"
          ? curState === "OPEN" ? "CLOSE" : "OPEN"
          : curState === "ON" ? "OFF" : "ON";

      const devLabel = DEVICE_ZH[dev] || dev;
      const devPower = Number(this.device_states[dev].power_w || 0.0);
      this.manual_override = true;
      this.thrashing_comparison = null;
      this.method_comparison = [];
      this.raw_http_count += 1;

      if (tgt === "OFF" || tgt === "CLOSE") {
        const freedW = curState === "ON" ? devPower : 0.0;
        this.device_states[dev].state = tgt;
        this.device_states[dev].last_switch_ts = this.timestamp;
        if (this.scenario_rules && this.scenario_rules.length > 0) {
          this.manual_rules[dev] = {
            rule_id: `R_MAN_${dev.toUpperCase()}`,
            target_device: dev,
            action: tgt,
            power_w: devPower,
            base_priority: 0.95,
            base_weight: 12.0,
            is_boolean_sensor: true,
            is_safety_critical: false,
            description: `手動控制：切換 ${devLabel} → ${tgt}（釋放 ${Math.round(freedW).toLocaleString("en-US")} W）`,
          };
        } else {
          delete this.manual_rules[dev];
        }
        if (curState !== tgt) {
          this.dispatched_http_count += 1;
          this.logCommands([{ target_device: dev, action: tgt }]);
        }
        const origCool = this.engine.cfg.cooldown_seconds;
        let res;
        try {
          this.engine.cfg.cooldown_seconds = 0;
          res = this.engine.coordinate(
            { timestamp: this.timestamp, power_budget_w: this.power_budget_w, current_device_states: this.device_states, triggered_rules: [] },
            this.mode,
            this.mode === "proposed",
            null
          );
        } finally {
          this.engine.cfg.cooldown_seconds = origCool;
        }
        this.device_states = res.updated_device_states;
        if (res.actual_dispatched_commands.length > 0) {
          this.dispatched_http_count += res.actual_dispatched_commands.length;
          this.logCommands(res.actual_dispatched_commands);
        }
        const { gNodes, gEdges } = this.buildManualGraph(
          this.device_states, [], [], [], res.queued_by_resource, res.rule_weights, res.waiting_queue
        );
        res.graph_nodes = gNodes;
        res.graph_edges = gEdges;
        this.last_result = res;
        const woken = res.selected_rules.join(", ");
        this.manual_feedback = {
          level: "ok",
          message: woken
            ? `已手動關閉 ${devLabel}（釋放 ${Math.round(freedW).toLocaleString("en-US")} W），等待佇列自動喚醒：${woken}。`
            : `已手動切換 ${devLabel} → ${tgt}（目前總功率 ${Math.round(res.total_allocated_power_w).toLocaleString("en-US")} W / ${Math.round(this.power_budget_w).toLocaleString("en-US")} W）。`,
        };
        return this.snapshot();
      }

      const ruleId = `R_MAN_${dev.toUpperCase()}`;
      const manualRule = {
        rule_id: ruleId,
        target_device: dev,
        action: tgt,
        power_w: devPower,
        base_priority: 0.7,
        is_boolean_sensor: true,
        is_safety_critical: false,
        description: `手動請求：開啟 ${devLabel} (${Math.round(tgt === "ON" ? devPower : 0).toLocaleString("en-US")} W)`,
      };

      const conflictingActive = [];
      for (const [otherDev, st] of Object.entries(this.device_states)) {
        if (otherDev === dev) continue;
        const oAct = normAction(st.state);
        if ((oAct === "ON" || oAct === "OPEN") && conflictType(dev, tgt, otherDev, oAct)) {
          conflictingActive.push([otherDev, oAct]);
        }
      }

      const conflictingSafety = [];
      for (const sr of this.scenario_rules || []) {
        if (sr.is_safety_critical && conflictType(dev, tgt, sr.target_device, normAction(sr.action))) {
          conflictingSafety.push(sr);
        }
      }

      if (this.mode === "fcfs") {
        this.device_states[dev].state = tgt;
        this.device_states[dev].last_switch_ts = this.timestamp;
        if (this.scenario_rules && this.scenario_rules.length > 0) this.manual_rules[dev] = manualRule;
        this.dispatched_http_count += 1;
        this.logCommands([{ target_device: dev, action: tgt }]);
        const activePwr = this.activePowerFromStates(this.device_states);
        const isOver = activePwr > this.power_budget_w + 1e-6;
        const { gNodes, gEdges } = this.buildManualGraph(
          this.device_states, [manualRule], [ruleId], [], [], { [ruleId]: 0.6 }, []
        );
        this.last_result = {
          decision_latency_ms: 0.05,
          total_allocated_power_w: round(activePwr, 1),
          selected_rules: [ruleId],
          rejected_by_conflict: [],
          queued_by_resource: [],
          dispatch_commands: [{ target_device: dev, action: tgt }],
          selected_total_weight: 0.6,
          rule_weights: { [ruleId]: 0.6 },
          updated_device_states: deepClone(this.device_states),
          actual_dispatched_commands: [{ target_device: dev, action: tgt }],
          raw_command_count: 1,
          state_switches: 1,
          conflict_count: conflictingActive.length + conflictingSafety.length,
          overload: isOver,
          waiting_queue: [],
          graph_nodes: gNodes,
          graph_edges: gEdges,
          solver_used: "fcfs_manual",
          fcfs_trace: [],
        };
        if (conflictingSafety.length > 0) {
          const snames = conflictingSafety.map((sr) => sr.rule_id).join("、");
          this.manual_feedback = { level: "conflict", message: `[FCFS 無協調] 已強制執行 ${devLabel} ${tgt}，違反安全規則 ${snames}！` };
        } else if (conflictingActive.length > 0) {
          const names = conflictingActive.map(([d, a]) => `${DEVICE_ZH[d] || d} ${a}`).join("、");
          this.manual_feedback = { level: "conflict", message: `[FCFS 無協調] 已強制執行 ${devLabel} ${tgt}，與運行中的 ${names} 發生語意衝突！` };
        } else if (isOver) {
          this.manual_feedback = { level: "overload", message: `[FCFS 無協調] 已強制執行 ${devLabel} ${tgt}，總功率 ${Math.round(activePwr).toLocaleString("en-US")} W 超過上限 ${Math.round(this.power_budget_w).toLocaleString("en-US")} W！` };
        } else {
          this.manual_feedback = { level: "ok", message: `[FCFS] 已手動切換 ${devLabel} → ${tgt}（目前總功率 ${Math.round(activePwr).toLocaleString("en-US")} W）。` };
        }
        return this.snapshot();
      }

      if (conflictingSafety.length > 0) {
        const snames = conflictingSafety.map((sr) => sr.rule_id).join("、");
        manualRule.description = `手動請求：${devLabel} ${tgt}（違反劇本安全規則 ${snames}，已攔截）`;
        const activePwr = this.activePowerFromStates(this.device_states);
        const qViews = this.mode === "proposed" ? this.engine.queue.getViews(this.timestamp, this.engine.cfg) : [];
        const { gNodes, gEdges } = this.buildManualGraph(
          this.device_states, [manualRule], [], [ruleId], [], { [ruleId]: 0.6 }, qViews
        );
        this.last_result = {
          decision_latency_ms: 0.08,
          total_allocated_power_w: round(activePwr, 1),
          selected_rules: gNodes.filter((n) => n.status === "selected").map((n) => n.rule_id),
          rejected_by_conflict: [ruleId],
          queued_by_resource: qViews.map((q) => q.rule.rule_id),
          dispatch_commands: [],
          selected_total_weight: this.last_result ? this.last_result.selected_total_weight : 0.0,
          rule_weights: Object.assign({}, (this.last_result && this.last_result.rule_weights) || {}, { [ruleId]: 0.6 }),
          updated_device_states: deepClone(this.device_states),
          actual_dispatched_commands: [],
          raw_command_count: 1,
          state_switches: 0,
          conflict_count: 0,
          overload: activePwr > this.power_budget_w + 1e-6,
          waiting_queue: qViews,
          graph_nodes: gNodes,
          graph_edges: gEdges,
          solver_used: "safety_rule_guard",
          fcfs_trace: [],
        };
        this.manual_feedback = { level: "conflict", message: `安全規則攔截：目前劇本存在安全保護規則 ${snames}，禁止手動執行 ${devLabel} ${tgt}。` };
        return this.snapshot();
      }

      if (conflictingActive.length > 0) {
        const names = conflictingActive.map(([d, a]) => `${DEVICE_ZH[d] || d} ${a}`).join("、");
        manualRule.description = `手動請求：${devLabel} ${tgt}（與運行中的 ${names} 語意衝突，已攔截）`;
        const activePwr = this.activePowerFromStates(this.device_states);
        const qViews = this.mode === "proposed" ? this.engine.queue.getViews(this.timestamp, this.engine.cfg) : [];
        const { gNodes, gEdges } = this.buildManualGraph(
          this.device_states, [manualRule], [], [ruleId], [], { [ruleId]: 0.6 }, qViews
        );
        this.last_result = {
          decision_latency_ms: 0.08,
          total_allocated_power_w: round(activePwr, 1),
          selected_rules: [],
          rejected_by_conflict: [ruleId],
          queued_by_resource: qViews.map((q) => q.rule.rule_id),
          dispatch_commands: [],
          selected_total_weight: 0.0,
          rule_weights: { [ruleId]: 0.6 },
          updated_device_states: deepClone(this.device_states),
          actual_dispatched_commands: [],
          raw_command_count: 1,
          state_switches: 0,
          conflict_count: 0,
          overload: activePwr > this.power_budget_w + 1e-6,
          waiting_queue: qViews,
          graph_nodes: gNodes,
          graph_edges: gEdges,
          solver_used: "conflict_graph_guard",
          fcfs_trace: [],
        };
        this.manual_feedback = { level: "conflict", message: `語意衝突攔截：無法在 ${names} 運行時開啟 ${devLabel} ${tgt}，請先關閉衝突裝置。` };
        return this.snapshot();
      }

      const alreadyQueuedSameAction = this.engine.queue
        .getViews(this.timestamp, this.engine.cfg)
        .some((qv) => qv.rule.target_device === dev && normAction(qv.rule.action) === tgt);

      const origCool = this.engine.cfg.cooldown_seconds;
      let res;
      try {
        this.engine.cfg.cooldown_seconds = 0;
        res = this.engine.coordinate(
          { timestamp: this.timestamp, power_budget_w: this.power_budget_w, current_device_states: this.device_states, triggered_rules: [manualRule] },
          this.mode,
          this.mode === "proposed",
          null
        );
      } finally {
        this.engine.cfg.cooldown_seconds = origCool;
      }
      this.device_states = res.updated_device_states;
      if (res.selected_rules.includes(ruleId)) {
        if (this.scenario_rules && this.scenario_rules.length > 0) this.manual_rules[dev] = manualRule;
        else delete this.manual_rules[dev];
        if (res.actual_dispatched_commands.length > 0) {
          this.dispatched_http_count += res.actual_dispatched_commands.length;
          this.logCommands(res.actual_dispatched_commands);
        }
        const { gNodes, gEdges } = this.buildManualGraph(
          this.device_states, [manualRule], [ruleId], [], res.queued_by_resource, res.rule_weights, res.waiting_queue
        );
        res.graph_nodes = gNodes;
        res.graph_edges = gEdges;
        this.last_result = res;
        this.manual_feedback = {
          level: "ok",
          message: `已核准手動開啟 ${devLabel} → ${tgt}（總功率 ${Math.round(res.total_allocated_power_w).toLocaleString("en-US")} W / ${Math.round(this.power_budget_w).toLocaleString("en-US")} W）。`,
        };
      } else {
        if (alreadyQueuedSameAction && this.mode === "proposed") {
          this.engine.queue.remove([ruleId]);
          res.waiting_queue = this.engine.queue.getViews(this.timestamp, this.engine.cfg);
          res.queued_by_resource = res.waiting_queue.map((q) => q.rule.rule_id);
          manualRule.description = `手動請求：${devLabel} ${tgt} (${Math.round(devPower).toLocaleString("en-US")} W，已於佇列等待中)`;
        } else {
          manualRule.description = `手動請求：${devLabel} ${tgt} (${Math.round(devPower).toLocaleString("en-US")} W，超過上限 ${Math.round(this.power_budget_w).toLocaleString("en-US")} W，排入佇列)`;
        }
        const qIds = Array.from(new Set([...res.queued_by_resource, ruleId]));
        const { gNodes, gEdges } = this.buildManualGraph(
          this.device_states, [manualRule], [], [], qIds, res.rule_weights, res.waiting_queue
        );
        res.graph_nodes = gNodes;
        res.graph_edges = gEdges;
        this.last_result = res;
        const proj = Math.round(res.total_allocated_power_w + devPower);
        this.manual_feedback = {
          level: "queued",
          message: `供電上限保護：${devLabel} (${Math.round(devPower).toLocaleString("en-US")} W) 加入後將達 ${proj.toLocaleString("en-US")} W > ${Math.round(this.power_budget_w).toLocaleString("en-US")} W，已保留現行裝置並維持於 Waiting Queue。`,
        };
      }
      return this.snapshot();
    }

    recalculate(params) {
      const p = params || {};
      if (p.mode && VALID_MODES.includes(p.mode)) this.mode = p.mode;
      if (p.power_budget_w !== undefined && p.power_budget_w !== null) this.power_budget_w = Number(p.power_budget_w);
      if (p.temperature_c !== undefined && p.temperature_c !== null) this.temperature_c = Number(p.temperature_c);

      if (this.manual_override) {
        if (this.mode === "fcfs") {
          const activePwr = this.activePowerFromStates(this.device_states);
          const isOver = activePwr > this.power_budget_w + 1e-6;
          if (this.last_result) {
            this.last_result.total_allocated_power_w = round(activePwr, 1);
            this.last_result.overload = isOver;
          }
          this.manual_feedback = isOver
            ? { level: "overload", message: `[FCFS 無協調] 目前負載 ${Math.round(activePwr).toLocaleString("en-US")} W 超過上限 ${Math.round(this.power_budget_w).toLocaleString("en-US")} W！` }
            : null;
          return this.snapshot();
        }
        const origCool = this.engine.cfg.cooldown_seconds;
        let res;
        try {
          this.engine.cfg.cooldown_seconds = 0;
          res = this.engine.coordinate(
            { timestamp: this.timestamp, power_budget_w: this.power_budget_w, current_device_states: this.device_states, triggered_rules: [] },
            this.mode,
            this.mode === "proposed",
            null
          );
        } finally {
          this.engine.cfg.cooldown_seconds = origCool;
        }
        this.device_states = res.updated_device_states;
        if (res.actual_dispatched_commands.length > 0) {
          this.dispatched_http_count += res.actual_dispatched_commands.length;
          this.logCommands(res.actual_dispatched_commands);
        }
        const { gNodes, gEdges } = this.buildManualGraph(
          this.device_states, [], [], [], res.queued_by_resource, res.rule_weights, res.waiting_queue
        );
        res.graph_nodes = gNodes;
        res.graph_edges = gEdges;
        this.last_result = res;
        return this.snapshot();
      }

      if (this.active_scenario) {
        return this.runScenario(this.active_scenario, {
          mode: this.mode,
          power_budget_w: this.power_budget_w,
          temperature_c: this.temperature_c,
        });
      }
      return this.snapshot();
    }

    snapshot() {
      let activePwr = 0.0;
      const devicesPayload = {};
      for (const [d, st] of Object.entries(this.device_states)) {
        const ns = normAction(st.state);
        if (ns === "ON") activePwr += Number(st.power_w || 0.0);
        devicesPayload[d] = { state: ns, power_w: st.power_w, last_switch_ts: st.last_switch_ts };
      }
      const r = this.last_result;
      const qViews = r ? r.waiting_queue : this.engine.queue.getViews(this.timestamp, this.engine.cfg);
      const queuePayload = qViews.map((qv) => ({
        rule_id: qv.rule.rule_id,
        target_device: qv.rule.target_device,
        action: normAction(qv.rule.action),
        power_w: Number(
          qv.rule.power_w !== undefined && qv.rule.power_w !== null
            ? qv.rule.power_w
            : DEFAULT_DEVICE_POWERS[qv.rule.target_device] || 0.0
        ),
        wait_minutes: qv.wait_minutes,
        urgency: qv.urgency,
        aging_factor: qv.aging_factor,
        current_weight: qv.current_weight,
        base_weight:
          qv.rule.base_weight !== undefined && qv.rule.base_weight !== null
            ? qv.rule.base_weight
            : qv.rule.base_priority,
      }));
      const conflictRate = r && r.raw_command_count > 0 ? round((r.conflict_count / r.raw_command_count) * 100.0, 1) : 0.0;

      return {
        timestamp: this.timestamp,
        virtual_elapsed_min: this.virtual_elapsed_min,
        mode: this.mode,
        power_budget_w: this.power_budget_w,
        temperature_c: this.temperature_c,
        mock_om2m: true,
        active_scenario: this.active_scenario,
        active_power_w: round(r ? r.total_allocated_power_w : activePwr, 1),
        overload: r ? Boolean(r.overload) : activePwr > this.power_budget_w,
        devices: devicesPayload,
        decision_latency_ms: r ? r.decision_latency_ms : 0.0,
        selected_rules: r ? r.selected_rules : [],
        rejected_by_conflict: r ? r.rejected_by_conflict : [],
        queued_by_resource: r ? r.queued_by_resource : [],
        selected_total_weight: r ? r.selected_total_weight : 0.0,
        rule_weights: r ? r.rule_weights : {},
        conflict_count: r ? r.conflict_count : 0,
        conflict_rate_pct: conflictRate,
        solver_used: r ? r.solver_used : "idle",
        dispatch_commands: r ? r.dispatch_commands : [],
        raw_http_count: this.raw_http_count,
        dispatched_http_count: this.dispatched_http_count,
        graph_nodes: r ? r.graph_nodes : [],
        graph_edges: r ? r.graph_edges : [],
        waiting_queue: queuePayload,
        fcfs_trace: r ? r.fcfs_trace : [],
        http_log: this.http_log,
        method_comparison: this.method_comparison,
        thrashing_comparison: this.thrashing_comparison,
        active_scenario_meta: SCENARIO_META[this.active_scenario || ""] || null,
        manual_feedback: this.manual_feedback,
      };
    }
  }

  const defaultSession = new StaticDemoSession();

  function handleRequest(url, method, body) {
    if (url === "/api/v1/demo/state") return defaultSession.snapshot();
    if (url === "/api/v1/demo/reset") return defaultSession.reset();
    if (url.startsWith("/api/v1/demo/scenario/")) {
      const sid = url.replace("/api/v1/demo/scenario/", "").split("?")[0];
      return defaultSession.runScenario(sid, body);
    }
    if (url === "/api/v1/demo/fast_forward") return defaultSession.fastForward((body && body.minutes) || 5);
    if (url === "/api/v1/demo/release_ac") return defaultSession.releaseDevice((body && body.device) || "AC");
    if (url === "/api/v1/demo/toggle_device") return defaultSession.toggleDevice(body && body.device, body && body.target_state);
    if (url === "/api/v1/demo/recalculate") return defaultSession.recalculate(body);
    throw new Error(`Unsupported static endpoint: ${method} ${url}`);
  }

  return {
    StaticDemoSession,
    CoordinationEngineJS,
    handleRequest,
    computeAging,
    computeRuleWeight,
  };
});
