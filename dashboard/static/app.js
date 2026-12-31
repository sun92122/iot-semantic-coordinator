(() => {
  "use strict";

  const BASE_DEVICES = ["AC", "Ventilation", "Dehumidifier", "Lamp", "WaterHeater"];
  const EXTRA_DEVICES = ["Window", "Heater"];
  const DEVICE_LABELS = {
    AC: "冷氣 AC",
    Ventilation: "換氣 Ventilation",
    Dehumidifier: "除濕機 Dehum.",
    Lamp: "照明 Lamp",
    WaterHeater: "熱水器 Heater",
    Window: "窗戶 Window",
    Heater: "暖氣 SpaceHeat",
  };
  const VALID_MODES = ["fcfs", "static_priority", "greedy_ratio", "static_ilp", "proposed"];

  let currentMode = "proposed";
  let cy = null;
  let benchmarkLoaded = false;
  let charts = {};
  let sliderTimer = null;
  let deckIndex = 0;
  let deckBusy = false;
  let focusMode = false;
  let highlightTimer = null;
  let runtimeMode = "static"; // "sidecar" | "static"
  let showExtraDevices = false;
  let latestDevicesData = {};

  const presenterChannel =
    typeof BroadcastChannel !== "undefined"
      ? new BroadcastChannel("iot-demo-presenter")
      : null;

  const $ = (id) => document.getElementById(id);
  const getDeck = () => window.PRESENTATION_DECK || [];

  function setRuntimeBadge(mode) {
    runtimeMode = mode;
    const badge = $("runtime-badge");
    if (badge) {
      if (mode === "sidecar") {
        badge.textContent = "Sidecar Live";
        badge.className = "runtime-badge live";
      } else {
        badge.textContent = "GitHub Pages Static";
        badge.className = "runtime-badge static";
      }
    }
    const mockChk = $("chk-mock-om2m");
    if (mockChk && mode === "static") {
      mockChk.checked = true;
      mockChk.disabled = true;
    }
    const om2mBtn = $("btn-om2m-settings");
    if (om2mBtn) {
      om2mBtn.classList.toggle("hidden", mode !== "sidecar");
    }
    const om2mDrawer = $("om2m-drawer");
    if (om2mDrawer && mode !== "sidecar") {
      om2mDrawer.classList.add("hidden");
    }
  }

  async function detectRuntime() {
    const host = window.location.hostname || "";
    if (window.location.protocol === "file:" || host.endsWith(".github.io")) {
      setRuntimeBadge("static");
      return;
    }
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 900);
      const resp = await fetch("/api/v1/health", { signal: ctrl.signal });
      clearTimeout(timer);
      if (resp.ok) {
        const j = await resp.json();
        if (j && j.status === "ok") {
          setRuntimeBadge("sidecar");
          return;
        }
      }
    } catch (_err) {
      // Fallback to in-browser exact KCG-ILP engine
    }
    setRuntimeBadge("static");
  }

  async function apiCall(url, method = "GET", body = null) {
    if (runtimeMode === "static") {
      if (url === "/api/v1/demo/benchmark") {
        const resp = await fetch("./data/benchmark_summary.json");
        if (!resp.ok) return { available: false, message: "找不到 ./data/benchmark_summary.json" };
        const data = await resp.json();
        data.available = true;
        return data;
      }
      if (window.StaticDemoEngine) {
        return window.StaticDemoEngine.handleRequest(url, method, body);
      }
      throw new Error("StaticDemoEngine not loaded");
    }
    const opts = { method, headers: { "Content-Type": "application/json" } };
    if (body !== null) opts.body = JSON.stringify(body);
    const resp = await fetch(url, opts);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  }

  function formatW(val) {
    return `${Math.round(val).toLocaleString("en-US")} W`;
  }

  function switchTab(tabName) {
    const isBench = tabName === "bench";
    $("tab-live").classList.toggle("active", !isBench);
    $("tab-bench").classList.toggle("active", isBench);
    $("panel-live").classList.toggle("active", !isBench);
    $("panel-bench").classList.toggle("active", isBench);
    if (isBench) return loadBenchmark();
    if (cy) setTimeout(() => cy.resize(), 40);
    return Promise.resolve();
  }

  function initCytoscape() {
    if (cy || typeof cytoscape === "undefined") return;
    cy = cytoscape({
      container: $("cy-graph"),
      elements: [],
      layout: { name: "circle", padding: 28 },
      style: [
        {
          selector: "node",
          style: {
            "background-color": "#e2e8f0",
            "border-color": "#64748b",
            "border-width": 2.5,
            label: "data(label)",
            "text-wrap": "wrap",
            "text-valign": "center",
            "text-halign": "center",
            "font-size": 10.5,
            "font-weight": 700,
            color: "#0f172a",
            width: 86,
            height: 86,
          },
        },
        {
          selector: "node[status = 'selected']",
          style: {
            "background-color": "#dc2626",
            "border-color": "#991b1b",
            "border-width": 3,
            color: "#ffffff",
          },
        },
        {
          selector: "node[status = 'conflict']",
          style: {
            "background-color": "#f1f5f9",
            "border-color": "#64748b",
            "border-style": "dashed",
            color: "#475569",
          },
        },
        {
          selector: "node[status = 'queued']",
          style: {
            "background-color": "#fef3c7",
            "border-color": "#d97706",
            color: "#92400e",
          },
        },
        {
          selector: "node.highlighted",
          style: {
            width: 90,
            height: 90,
            "border-width": 4.5,
            "border-color": "#1d4ed8",
            "z-index": 20,
          },
        },
        {
          selector: "edge[ctype = 'direct']",
          style: {
            width: 3,
            "line-color": "#dc2626",
            "curve-style": "bezier",
            label: "data(edgeLabel)",
            "font-size": 9.5,
            "font-weight": 700,
            color: "#991b1b",
            "text-background-color": "#ffffff",
            "text-background-opacity": 0.92,
            "text-background-padding": 2,
          },
        },
        {
          selector: "edge[ctype = 'semantic']",
          style: {
            width: 3,
            "line-color": "#7c3aed",
            "line-style": "dashed",
            "curve-style": "bezier",
            label: "data(edgeLabel)",
            "font-size": 9.5,
            "font-weight": 700,
            color: "#5b21b6",
            "text-background-color": "#ffffff",
            "text-background-opacity": 0.92,
            "text-background-padding": 2,
          },
        },
      ],
      userZoomingEnabled: false,
      userPanningEnabled: false,
      boxSelectionEnabled: false,
    });
  }

  function renderGraphRuleLegend(nodes) {
    const legend = $("graph-rule-legend");
    if (!legend) return;
    if (!nodes || nodes.length === 0) {
      legend.innerHTML = "";
      legend.classList.add("hidden");
      return;
    }

    const statusMeta = {
      selected: { label: "選中", cls: "selected" },
      conflict: { label: "衝突", cls: "conflict" },
      queued: { label: "佇列", cls: "queued" },
      excluded: { label: "排除", cls: "excluded" },
    };

    legend.innerHTML = "";
    const title = document.createElement("div");
    title.className = "graph-rule-title";
    title.textContent = "規則說明 Rule Reference";
    legend.appendChild(title);

    const list = document.createElement("div");
    list.className = "graph-rule-list";

    nodes.forEach((n) => {
      const meta = statusMeta[n.status] || statusMeta.excluded;
      const row = document.createElement("div");
      row.className = "graph-rule-item";

      const badge = document.createElement("span");
      badge.className = `rule-id-chip ${meta.cls}`;
      badge.textContent = `${n.rule_id} · ${meta.label}`;
      row.appendChild(badge);

      if (n.is_safety_critical) {
        const safe = document.createElement("span");
        safe.className = "rule-safety-tag";
        safe.textContent = "安全";
        row.appendChild(safe);
      }

      const desc = document.createElement("span");
      desc.className = "rule-desc-text";
      desc.textContent = n.description || `${DEVICE_LABELS[n.device] || n.device} ${n.action}`;
      row.appendChild(desc);

      const right = document.createElement("span");
      right.className = "rule-meta-text";
      const wStr = Number(n.weight || 0).toFixed(2);
      const pStr = `${Math.round(n.power_w || 0).toLocaleString("en-US")} W`;
      right.textContent = `W=${wStr} · ${pStr}`;
      row.appendChild(right);

      row.addEventListener("mouseenter", () => {
        if (!cy) return;
        const target = cy.getElementById(n.id);
        if (target && target.length) target.addClass("highlighted");
      });
      row.addEventListener("mouseleave", () => {
        if (!cy) return;
        const target = cy.getElementById(n.id);
        if (target && target.length) target.removeClass("highlighted");
      });

      list.appendChild(row);
    });

    legend.appendChild(list);
    legend.classList.remove("hidden");
  }

  function renderGraph(nodes, edges, scenarioId) {
    const emptyEl = $("cy-empty");
    if (!nodes || nodes.length === 0) {
      emptyEl.classList.remove("hidden");
      if (cy) cy.elements().remove();
      renderGraphRuleLegend([]);
      return;
    }
    emptyEl.classList.add("hidden");
    initCytoscape();
    if (!cy) {
      renderGraphRuleLegend(nodes);
      return;
    }

    const presets = {
      "1": {
        R1: { x: 110, y: 70 },
        R4: { x: 110, y: 220 },
        R2: { x: 295, y: 70 },
        R3: { x: 295, y: 220 },
        R5: { x: 460, y: 145 },
      },
      "3": {
        R1: { x: 110, y: 65 },
        R2: { x: 110, y: 225 },
        R3: { x: 295, y: 65 },
        R4: { x: 295, y: 225 },
        R5: { x: 470, y: 145 },
      },
      "4": {
        R_SAFE: { x: 140, y: 80 },
        R1_AGED: { x: 340, y: 80 },
        R5_AGED: { x: 190, y: 225 },
        R4: { x: 390, y: 225 },
      },
    };
    const presetPos = presets[scenarioId] || null;

    const elements = [];
    nodes.forEach((n) => {
      const item = {
        data: {
          id: n.id,
          label: n.label,
          status: n.status,
        },
      };
      if (presetPos && presetPos[n.id]) item.position = presetPos[n.id];
      elements.push(item);
    });

    edges.forEach((e) => {
      elements.push({
        data: {
          id: e.id,
          source: e.source,
          target: e.target,
          ctype: e.conflict_type === "semantic" ? "semantic" : "direct",
          edgeLabel: e.conflict_type === "direct" ? "直接衝突" : "語意衝突",
        },
      });
    });

    cy.elements().remove();
    cy.add(elements);
    cy.resize();
    if (presetPos && nodes.every((n) => presetPos[n.id])) {
      cy.layout({ name: "preset", fit: true, padding: 28 }).run();
    } else {
      cy.layout({ name: "circle", fit: true, padding: 28 }).run();
    }
    renderGraphRuleLegend(nodes);
  }

  function renderAppliances(devices, flickerAC) {
    latestDevicesData = devices || {};
    const grid = $("appliance-grid");
    grid.innerHTML = "";
    const devList = [...BASE_DEVICES];
    const extraDefaults = { Window: { state: "CLOSE", power_w: 0 }, Heater: { state: "OFF", power_w: 1500 } };
    EXTRA_DEVICES.forEach((d) => {
      if (showExtraDevices || (devices && Object.prototype.hasOwnProperty.call(devices, d))) {
        devList.push(d);
      }
    });
    grid.style.gridTemplateColumns = `repeat(${Math.min(devList.length, 7)}, minmax(0, 1fr))`;

    devList.forEach((dev) => {
      const info = (devices && devices[dev]) || extraDefaults[dev] || { state: "OFF", power_w: 0 };
      const isOn = info.state === "ON" || info.state === "OPEN";
      const hint = dev === "Window" ? (isOn ? "點擊關窗" : "點擊開窗") : (isOn ? "點擊關閉" : "點擊開啟");
      const card = document.createElement("button");
      card.type = "button";
      card.className = `app-card${isOn ? " on" : ""}`;
      card.setAttribute("data-device", dev);
      card.title = `${DEVICE_LABELS[dev] || dev} — ${hint}（套用協調規則）`;
      if (flickerAC && dev === "AC") card.classList.add("flicker");
      card.innerHTML = `
        <div class="app-name">${DEVICE_LABELS[dev] || dev}</div>
        <div class="app-power">${Math.round(info.power_w).toLocaleString("en-US")} W</div>
        <span class="app-lamp">${info.state}</span>
        <span class="app-toggle-hint">${hint}</span>
      `;
      card.addEventListener("click", async () => {
        const data = await apiCall("/api/v1/demo/toggle_device", "POST", { device: dev });
        renderState(data);
      });
      grid.appendChild(card);
    });
  }

  function renderComparisonStrip(rows, activeMode, scenarioId) {
    const card = $("comparison-card");
    const strip = $("comparison-strip");
    if (!rows || rows.length === 0) {
      card.classList.add("hidden");
      strip.innerHTML = "";
      return;
    }
    card.classList.remove("hidden");
    strip.innerHTML = "";
    strip.style.gridTemplateColumns = `repeat(${rows.length}, minmax(0, 1fr))`;

    rows.forEach((r) => {
      const item = document.createElement("button");
      item.type = "button";
      const isProposed = r.method === "proposed";
      const isCurrent = r.method === activeMode;
      const isBad = r.overload || r.conflict_count > 0;
      item.className = `cmp-tile${isProposed ? " proposed" : ""}${isCurrent ? " current" : ""}${isBad ? " bad" : ""}`;
      const selStr = r.selected_rules && r.selected_rules.length ? r.selected_rules.join(",") : "—";
      item.innerHTML = `
        <div class="cmp-title">${r.label}</div>
        <div class="cmp-power">${formatW(r.power_w)} · W=${Number(r.selected_weight).toFixed(1)}</div>
        <div class="cmp-sel">${selStr}</div>
        <div class="cmp-note${isBad ? " bad" : isProposed ? " good" : ""}">${r.highlight_note}</div>
      `;
      item.addEventListener("click", async () => {
        if (!scenarioId) return;
        const data = await apiCall(`/api/v1/demo/scenario/${scenarioId}`, "POST", {
          mode: r.method,
          power_budget_w: Number($("slider-budget").value),
          mock_om2m: $("chk-mock-om2m").checked,
        });
        renderState(data);
      });
      strip.appendChild(item);
    });
  }

  function renderThrashingCard(payload) {
    const card = $("thrashing-card");
    if (!payload || !payload.timeline) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    const sw = payload.summary_switches || {};
    $("thrashing-summary-badges").innerHTML = `
      <span class="th-badge bad">FCFS 切換 ${sw.fcfs ?? 0} 次</span>
      <span class="th-badge warn">Static ILP 切換 ${sw.static_ilp ?? 0} 次</span>
      <span class="th-badge good">Proposed 僅 ${sw.proposed ?? 0} 次 (含安全破鎖)</span>
    `;
    const tbody = $("thrashing-table").querySelector("tbody");
    tbody.innerHTML = "";
    const cellHtml = (m) => {
      let cls = "hold";
      let label = m.ac_state;
      if (m.status_tag === "SAFE OVERRIDE") {
        cls = "override";
        label = `${m.ac_state} · 安全破鎖!`;
      } else if (m.status_tag === "LOCKED") {
        cls = "locked";
        label = `${m.ac_state} · 冷卻鎖定`;
      } else if (m.status_tag === "SWITCH") {
        cls = "switch";
        label = `${m.ac_state} · 切換`;
      }
      return `<span class="step-chip ${cls}">${label}</span>`;
    };
    payload.timeline.forEach((row) => {
      const tr = document.createElement("tr");
      if (row.overload_event) tr.className = "overload-row";
      tr.innerHTML = `
        <td class="mono">Step ${row.step} (+${row.offset_s}s)</td>
        <td>${row.note}</td>
        <td>${cellHtml(row.methods.fcfs)}</td>
        <td>${cellHtml(row.methods.static_ilp)}</td>
        <td>${cellHtml(row.methods.proposed)}</td>
      `;
      tbody.appendChild(tr);
    });
  }

  function renderQueue(queueItems) {
    const list = $("queue-list");
    if (!queueItems || queueItems.length === 0) {
      list.innerHTML = `<div class="empty-inline">目前等待佇列為空（僅供電不足而落選的規則會進入佇列）。</div>`;
      return;
    }
    list.innerHTML = "";
    queueItems.forEach((q) => {
      const fPct = Math.min(100, Math.round(q.aging_factor * 100));
      const wScaleMax = q.base_weight > 1.5 ? 12.0 : 1.5;
      const wPct = Math.min(100, Math.round((q.current_weight / wScaleMax) * 100));
      const row = document.createElement("div");
      row.className = "queue-item";
      row.innerHTML = `
        <div class="queue-top">
          <strong>${q.rule_id} · ${q.target_device} ${q.action} (${Math.round(q.power_w)} W)</strong>
          <span class="meta-chip">等待 ${q.wait_minutes.toFixed(1)} min</span>
        </div>
        <div class="queue-bars">
          <div>
            <div class="bar-label"><span>老化 F(t)</span><span>${q.aging_factor.toFixed(3)}</span></div>
            <div class="mini-track"><div class="mini-fill aging" style="width:${fPct}%"></div></div>
          </div>
          <div>
            <div class="bar-label"><span>動態權重 W(t)</span><span>${q.current_weight.toFixed(2)}</span></div>
            <div class="mini-track"><div class="mini-fill weight" style="width:${wPct}%"></div></div>
          </div>
        </div>
      `;
      list.appendChild(row);
    });
  }

  function renderHttpLog(logs) {
    const el = $("http-log");
    if (!logs || logs.length === 0) {
      el.innerHTML = `<div class="empty-inline">尚未發送 oneM2M CIN 控制請求。</div>`;
      return;
    }
    el.innerHTML = "";
    logs.slice(0, 14).forEach((entry) => {
      const row = document.createElement("div");
      row.className = `log-row ${entry.mode === "MOCK" ? "mock" : "live"}`;
      row.innerHTML = `
        <span><strong>${entry.method}</strong> /Actuators/${entry.device}/DATA → <b>${entry.action}</b></span>
        <span>${entry.status}</span>
      `;
      el.appendChild(row);
    });
  }

  function renderState(data) {
    currentMode = data.mode || currentMode;
    VALID_MODES.forEach((m) => {
      const btn = $(`btn-mode-${m}`);
      if (btn) btn.classList.toggle("active", currentMode === m);
    });
    $("chk-mock-om2m").checked = Boolean(data.mock_om2m);

    $("slider-temp").value = data.temperature_c;
    $("val-temp").textContent = `${Number(data.temperature_c).toFixed(1)}°C`;
    $("slider-budget").value = data.power_budget_w;
    $("val-budget").textContent = formatW(data.power_budget_w);

    // Scenario meta banner
    const banner = $("scenario-banner");
    if (data.active_scenario_meta) {
      banner.classList.remove("hidden");
      $("scenario-title").textContent = data.active_scenario_meta.title;
      $("scenario-subtitle").textContent = data.active_scenario_meta.subtitle;
    } else {
      banner.classList.add("hidden");
    }

    // KPIs
    $("kpi-latency").textContent = `${Number(data.decision_latency_ms || 0).toFixed(2)} ms`;
    $("kpi-solver").textContent = `solver: ${data.solver_used || "idle"}`;

    const cRate = Number(data.conflict_rate_pct || 0);
    const cEl = $("kpi-conflict");
    cEl.textContent = `${cRate.toFixed(1)}%`;
    cEl.className = `kpi-value ${cRate > 0 ? "bad" : "ok"}`;
    $("kpi-conflict-cnt").textContent = `${data.conflict_count || 0} conflicts`;

    $("kpi-weight").textContent = Number(data.selected_total_weight || 0).toFixed(2);
    $("kpi-selected").textContent =
      data.selected_rules && data.selected_rules.length > 0
        ? `Selected: ${data.selected_rules.join(", ")}`
        : "Selected: —";

    $("kpi-clock").textContent = `+${data.virtual_elapsed_min || 0} min`;
    $("kpi-queue-cnt").textContent = `Queue: ${(data.waiting_queue || []).length} rules`;

    // Power Meter
    const maxScale = 5000.0;
    const pwr = Number(data.active_power_w || 0);
    const cap = Number(data.power_budget_w || 3000);
    const isOver = Boolean(data.overload);

    $("power-current").textContent = formatW(pwr);
    $("power-current").className = `power-big${isOver ? " overload" : ""}`;
    $("power-limit").textContent = formatW(cap);

    const fillPct = Math.min(100, (pwr / maxScale) * 100);
    const fillEl = $("power-fill");
    fillEl.style.width = `${fillPct}%`;
    fillEl.className = `power-fill${isOver ? " overload" : ""}`;

    const redPct = Math.min(100, (cap / maxScale) * 100);
    $("power-redline").style.left = `${redPct}%`;
    $("power-redline-label").textContent = formatW(cap);

    const badge = $("power-badge");
    badge.textContent = isOver ? "OVERLOAD" : "SAFE";
    badge.className = `status-pill ${isOver ? "overload" : "safe"}`;

    // FCFS flicker trace banner
    const trace = data.fcfs_trace || [];
    const flickerAC = data.mode === "fcfs" && data.active_scenario === "1" && trace.length > 0;
    if (flickerAC) {
      $("fcfs-banner").classList.remove("hidden");
      $("fcfs-trace-text").textContent = trace
        .map((t) => `${t.rule_id}:${t.target_device} ${t.action}${t.conflict ? "(!)" : ""}`)
        .join(" → ");
    } else {
      $("fcfs-banner").classList.add("hidden");
    }

    if (data.devices && EXTRA_DEVICES.some((d) => Object.prototype.hasOwnProperty.call(data.devices, d))) {
      showExtraDevices = true;
      const extraChk = $("chk-extra-devices");
      if (extraChk) extraChk.checked = true;
    }
    renderAppliances(data.devices || {}, flickerAC);
    const mf = $("manual-feedback");
    if (mf) {
      if (data.manual_feedback && data.manual_feedback.message) {
        mf.textContent = data.manual_feedback.message;
        mf.className = `manual-feedback ${data.manual_feedback.level || "ok"}`;
      } else {
        mf.textContent = "";
        mf.className = "manual-feedback hidden";
      }
    }
    renderGraph(data.graph_nodes || [], data.graph_edges || [], data.active_scenario);
    renderComparisonStrip(data.method_comparison || [], currentMode, data.active_scenario);
    renderThrashingCard(data.thrashing_comparison || null);
    renderQueue(data.waiting_queue || []);

    $("http-raw").textContent = data.raw_http_count ?? 0;
    $("http-sent").textContent = data.dispatched_http_count ?? 0;
    renderHttpLog(data.http_log || []);
  }

  async function loadBenchmark() {
    if (benchmarkLoaded) return;
    const data = await apiCall("/api/v1/demo/benchmark");
    const tbody = $("bench-table").querySelector("tbody");
    if (!data.available) {
      tbody.innerHTML = `<tr><td colspan="10" class="empty-inline">${data.message}</td></tr>`;
      return;
    }

    const order = ["fcfs", "static_priority", "greedy_ratio", "static_ilp", "proposed"];
    tbody.innerHTML = "";
    order.forEach((m) => {
      const r = data.scenario_c[m];
      if (!r) return;
      const tr = document.createElement("tr");
      if (m === "proposed") tr.className = "highlight-row";
      tr.innerHTML = `
        <td>${r.label}</td>
        <td>${r.conflict_rate_pct.toFixed(2)}%</td>
        <td>${r.latency_mean_ms.toFixed(2)}</td>
        <td>${r.latency_p95_ms.toFixed(2)}</td>
        <td>${r.state_switching_per_hr.toFixed(2)}</td>
        <td>${r.rule_satisfaction_pct.toFixed(1)}%</td>
        <td>${r.resource_utilization_pct.toFixed(1)}%</td>
        <td>${r.overload_count}</td>
        <td>${r.waiting_time_mean_min.toFixed(2)}</td>
        <td>${r.waiting_time_max_min.toFixed(2)}</td>
      `;
      tbody.appendChild(tr);
    });

    if (typeof Chart !== "undefined") {
      const ts = data.trace_sample;
      charts.power = new Chart($("chart-power-trace"), {
        type: "line",
        data: {
          labels: ts.hours.map((h) => `${Math.floor(h).toString().padStart(2, "0")}:00`),
          datasets: [
            { label: "FCFS (Lab 7)", data: ts.fcfs, borderColor: "#dc2626", borderWidth: 1.8, pointRadius: 0, tension: 0.15 },
            { label: "Static-Weight ILP", data: ts.static_ilp, borderColor: "#2563eb", borderDash: [4, 3], borderWidth: 1.6, pointRadius: 0, tension: 0.15 },
            { label: "Proposed Method", data: ts.proposed, borderColor: "#059669", borderWidth: 2.2, pointRadius: 0, tension: 0.15 },
            { label: "Budget (3,000 W)", data: ts.hours.map(() => ts.power_budget_w), borderColor: "#991b1b", borderDash: [6, 4], borderWidth: 1.5, pointRadius: 0 },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          scales: { y: { beginAtZero: true, title: { display: true, text: "Watts (W)" } } },
        },
      });

      const sd = data.scenario_d;
      charts.scale = new Chart($("chart-scalability"), {
        type: "line",
        data: {
          labels: sd.map((r) => `N=${r.num_rules}`),
          datasets: [
            { label: "Proposed Mean (ms)", data: sd.map((r) => r.proposed_mean_ms), borderColor: "#059669", backgroundColor: "#059669", tension: 0.2 },
            { label: "Proposed P95 (ms)", data: sd.map((r) => r.proposed_p95_ms), borderColor: "#0f766e", borderDash: [5, 3], tension: 0.2 },
            { label: "Greedy Mean (ms)", data: sd.map((r) => r.greedy_mean_ms), borderColor: "#d97706", tension: 0.2 },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          scales: { y: { beginAtZero: true, title: { display: true, text: "Latency (ms)" } } },
        },
      });

      const wm = ["static_priority", "greedy_ratio", "static_ilp", "proposed"];
      charts.wait = new Chart($("chart-waiting"), {
        type: "bar",
        data: {
          labels: ["Static Priority", "Greedy (W/p)", "Static ILP", "Proposed"],
          datasets: [
            { label: "Mean Wait (min)", data: wm.map((m) => data.scenario_c[m].waiting_time_mean_min), backgroundColor: "#3b82f6" },
            { label: "Max Wait (min)", data: wm.map((m) => data.scenario_c[m].waiting_time_max_min), backgroundColor: "#f97316" },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          scales: { y: { beginAtZero: true, title: { display: true, text: "Minutes" } } },
        },
      });
    }
    benchmarkLoaded = true;
  }

  /* ================= Presenter Sync Controller ================= */
  function pulseHighlight(sectionId) {
    document.querySelectorAll(".slide-highlight").forEach((el) => {
      el.classList.remove("slide-highlight");
    });
    if (!sectionId) return;
    const target = $(sectionId);
    if (!target) return;
    clearTimeout(highlightTimer);
    target.classList.add("slide-highlight");
    highlightTimer = setTimeout(() => target.classList.remove("slide-highlight"), 2800);
  }

  function broadcastSync() {
    if (presenterChannel) {
      presenterChannel.postMessage({ type: "SYNC_STEP", index: deckIndex, focusMode });
    }
  }

  async function goToDeckStep(newIdx, broadcast = true) {
    const deck = getDeck();
    if (!deck.length || deckBusy) return;
    deckIndex = Math.max(0, Math.min(deck.length - 1, newIdx));
    const step = deck[deckIndex];
    deckBusy = true;
    try {
      let latestState = null;
      for (const act of step.actions || []) {
        if (act.type === "tab") {
          await switchTab(act.tab);
        } else if (act.type === "reset") {
          latestState = await apiCall("/api/v1/demo/reset", "POST");
        } else if (act.type === "scenario") {
          latestState = await apiCall(`/api/v1/demo/scenario/${act.id}`, "POST", {
            mode: act.mode || "proposed",
            power_budget_w: act.power_budget_w,
            mock_om2m: $("chk-mock-om2m").checked,
          });
        } else if (act.type === "fast_forward") {
          latestState = await apiCall("/api/v1/demo/fast_forward", "POST", {
            minutes: act.minutes || 5,
          });
        } else if (act.type === "release_ac") {
          latestState = await apiCall("/api/v1/demo/release_ac", "POST", {
            device: act.device || "AC",
          });
        }
      }
      if (latestState) renderState(latestState);
      pulseHighlight(step.highlightId);
      if (broadcast) broadcastSync();
    } finally {
      deckBusy = false;
    }
  }

  function toggleFocusMode(forceVal = null, broadcast = true) {
    focusMode = forceVal === null ? !focusMode : Boolean(forceVal);
    document.body.classList.toggle("presentation-focus", focusMode);
    if (cy) setTimeout(() => cy.resize(), 80);
    if (broadcast) broadcastSync();
  }

  function scheduleRecalc() {
    clearTimeout(sliderTimer);
    sliderTimer = setTimeout(async () => {
      const data = await apiCall("/api/v1/demo/recalculate", "POST", {
        mode: currentMode,
        power_budget_w: Number($("slider-budget").value),
        temperature_c: Number($("slider-temp").value),
        mock_om2m: $("chk-mock-om2m").checked,
      });
      renderState(data);
    }, 90);
  }

  function wireEvents() {
    $("tab-live").addEventListener("click", () => switchTab("live"));
    $("tab-bench").addEventListener("click", () => switchTab("bench"));

    VALID_MODES.forEach((m) => {
      const btn = $(`btn-mode-${m}`);
      if (!btn) return;
      btn.addEventListener("click", async () => {
        currentMode = m;
        const data = await apiCall("/api/v1/demo/recalculate", "POST", {
          mode: m,
          mock_om2m: $("chk-mock-om2m").checked,
        });
        renderState(data);
      });
    });

    $("btn-reset").addEventListener("click", async () => {
      const data = await apiCall("/api/v1/demo/reset", "POST");
      renderState(data);
    });

    const scenarioDefaults = [
      ["btn-sc1", "1", 3000],
      ["btn-sc2", "2", 3000],
      ["btn-sc3", "3", 2000],
      ["btn-sc4", "4", 3000],
      ["btn-sc5", "5", 3000],
    ];
    scenarioDefaults.forEach(([id, scId, defaultBudget]) => {
      const el = $(id);
      if (!el) return;
      el.addEventListener("click", async () => {
        const body = {
          mode: currentMode,
          power_budget_w: scId === "1" || scId === "2" ? Number($("slider-budget").value) : defaultBudget,
          mock_om2m: $("chk-mock-om2m").checked,
        };
        const data = await apiCall(`/api/v1/demo/scenario/${scId}`, "POST", body);
        renderState(data);
      });
    });

    $("btn-ff5").addEventListener("click", async () => {
      const data = await apiCall("/api/v1/demo/fast_forward", "POST", { minutes: 5 });
      renderState(data);
    });

    $("btn-rel-ac").addEventListener("click", async () => {
      const data = await apiCall("/api/v1/demo/release_ac", "POST", { device: "AC" });
      renderState(data);
    });

    $("slider-temp").addEventListener("input", () => {
      $("val-temp").textContent = `${Number($("slider-temp").value).toFixed(1)}°C`;
      scheduleRecalc();
    });

    $("slider-budget").addEventListener("input", () => {
      $("val-budget").textContent = formatW(Number($("slider-budget").value));
      scheduleRecalc();
    });

    $("chk-mock-om2m").addEventListener("change", () => scheduleRecalc());

    const extraChk = $("chk-extra-devices");
    if (extraChk) {
      extraChk.addEventListener("change", () => {
        showExtraDevices = extraChk.checked;
        renderAppliances(latestDevicesData, false);
      });
    }

    // Sidecar-only OM2M connection drawer controls
    const setPill = (elId, label, info) => {
      const el = $(elId);
      if (!el) return;
      if (!info) {
        el.textContent = `${label}：未檢測`;
        el.className = "om2m-pill unknown";
        return;
      }
      if (info.ok) {
        el.textContent = `${label}：已連線 (${info.status})`;
        el.className = "om2m-pill ok";
      } else {
        const detail = info.status ? `HTTP ${info.status}` : "無法連線";
        el.textContent = `${label}：未就緒 (${detail})`;
        el.className = "om2m-pill fail";
      }
    };

    const loadOm2mStatus = async (probe = true) => {
      if (runtimeMode !== "sidecar") return;
      const fb = $("om2m-status-feedback");
      if (fb) fb.textContent = "查詢中…";
      try {
        const data = await apiCall(`/api/v1/om2m/status?probe=${probe ? "true" : "false"}`, "GET");
        if (data.config) {
          $("om2m-in-url").value = data.config.in_cse_url || "";
          $("om2m-mn-url").value = data.config.mn_cse_url || "";
          $("om2m-origin").value = data.config.origin || "";
          $("om2m-target-cse").value = data.config.actuator_target_cse || "in";
        }
        const conn = data.connectivity || null;
        setPill("om2m-status-in", "IN-CSE", conn && conn.in_cse);
        setPill("om2m-status-mn", "MN-CSE", conn && conn.mn_cse);
        setPill("om2m-status-reg", "MN → IN 註冊", conn && conn.mn_registered_in_in);
        if (fb) {
          fb.textContent = conn
            ? conn.ready
              ? "資源樹已就緒，可關閉 Mock OM2M 進行實機派發"
              : "尚未完全就緒，請先執行 uv run om2m-init"
            : "";
        }
      } catch (err) {
        if (fb) fb.textContent = `讀取狀態失敗：${err.message}`;
      }
    };

    const om2mBtn = $("btn-om2m-settings");
    if (om2mBtn) {
      om2mBtn.addEventListener("click", async () => {
        const drawer = $("om2m-drawer");
        if (!drawer) return;
        const willOpen = drawer.classList.contains("hidden");
        drawer.classList.toggle("hidden", !willOpen);
        if (willOpen) await loadOm2mStatus(true);
      });
    }
    const om2mClose = $("btn-om2m-close");
    if (om2mClose) {
      om2mClose.addEventListener("click", () => $("om2m-drawer").classList.add("hidden"));
    }
    const om2mProbe = $("btn-om2m-probe");
    if (om2mProbe) {
      om2mProbe.addEventListener("click", () => loadOm2mStatus(true));
    }
    const om2mSave = $("btn-om2m-save");
    if (om2mSave) {
      om2mSave.addEventListener("click", async () => {
        const fb = $("om2m-status-feedback");
        try {
          await apiCall("/api/v1/om2m/config", "POST", {
            in_cse_url: $("om2m-in-url").value.trim(),
            mn_cse_url: $("om2m-mn-url").value.trim(),
            origin: $("om2m-origin").value.trim(),
            actuator_target_cse: $("om2m-target-cse").value,
          });
          if (fb) fb.textContent = "已儲存設定，重新檢測中…";
          await loadOm2mStatus(true);
        } catch (err) {
          if (fb) fb.textContent = `儲存失敗：${err.message}`;
        }
      });
    }
    const om2mSync = $("btn-om2m-sync");
    if (om2mSync) {
      om2mSync.addEventListener("click", async () => {
        const fb = $("om2m-status-feedback");
        try {
          const rep = await apiCall("/api/v1/om2m/sync_states", "POST");
          if (fb) fb.textContent = `已同步 ${rep.synced_count}/${rep.total_devices} 台致動器狀態 (${rep.target_cse.toUpperCase()}-CSE)`;
        } catch (err) {
          if (fb) fb.textContent = `同步失敗：${err.message}`;
        }
      });
    }

    // Open Presenter Notes window (contains stepwise progress & presentation controls)
    const openPresenterBtn = $("btn-open-presenter");
    if (openPresenterBtn) {
      openPresenterBtn.addEventListener("click", () => {
        window.open("./presenter.html", "iotPresenter", "width=860,height=720");
      });
    }

    // Global presentation keyboard shortcuts
    window.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "ArrowRight" || e.key === "PageDown" || e.key === " ") {
        e.preventDefault();
        goToDeckStep(deckIndex + 1);
      } else if (e.key === "ArrowLeft" || e.key === "PageUp") {
        e.preventDefault();
        goToDeckStep(deckIndex - 1);
      } else if (e.key === "r" || e.key === "R") {
        e.preventDefault();
        goToDeckStep(0);
      } else if (e.key === "p" || e.key === "P") {
        e.preventDefault();
        toggleFocusMode();
      }
    });

    if (presenterChannel) {
      presenterChannel.addEventListener("message", (ev) => {
        if (!ev.data) return;
        if (ev.data.type === "GOTO_STEP" && typeof ev.data.index === "number") {
          goToDeckStep(ev.data.index, false);
        } else if (ev.data.type === "TOGGLE_FOCUS") {
          toggleFocusMode(null, true);
        } else if (ev.data.type === "REQUEST_SYNC") {
          broadcastSync();
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    wireEvents();
    await detectRuntime();
    const initial = await apiCall("/api/v1/demo/state");
    renderState(initial);
  });
})();
