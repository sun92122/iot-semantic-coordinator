# 專案技術規格書 (spec.md)
## Resource-Aware Semantic Rule Coordination Using Conflict Graphs in oneM2M IoT Systems

- **文件版本**：1.0
- **專案團隊**：洪嘉妤、薛皓陽、蔡皓宇
- **依據文件**：`IMPLEMENTATION_PLAN.md`、`DEMO.md`
- **技術核心**：Eclipse OM2M (IN-CSE / MN-CSE)、Semantic IPE (Apache Jena / SPARQL)、Conflict Graph、Knapsack with Conflict Graph (KCG-ILP)、Python FastAPI Sidecar、Web Demo Dashboard

---

## 1. 專案目標與系統範疇

本專案旨在不修改 oneM2M 核心標準的前提下，於 Eclipse OM2M 的 `Semantic IPE` 決策層導入**資源感知語意規則協調機制 (Resource-Aware Semantic Rule Coordination)**，解決多條語意規則同時觸發時面臨的四大核心問題：

1. **語意動作衝突消解**：消除同一裝置同時收到互斥指令（如 `AC ON` 與 `AC OFF`）及環境拮抗動作所導致的不可預期狀態與重複控制封包，將衝突率降至 **0%**。
2. **供電上限約束與省電決策**：在系統總供電上限（預設 `3,000 W`）下，結合裝置即時負載狀態與帶衝突圖的背包整數線性規劃（KCG-ILP），最大化規則總權重；當多組解同分時，嚴格偏好總功耗較低的組合。
3. **動態公平性與防飢餓**：透過自適應動態權重與等待佇列老化機制，確保低優先權規則在長期等待後能於資源釋放時獲得排程，同時以有界老化函數與安全權重加成保障安全/過載保護規則絕不被覆寫。
4. **端對端整合與視覺化驗證**：透過本機 Sidecar Microservice 架構讓離線模擬器、實機 Eclipse OM2M 與 Web Demo Dashboard 共用同一套決策核心，並支援 24 小時多基準線（5 組 Baseline）實驗評估與雙視窗即時互動展示。

---

## 2. 系統架構與部署配置

### 2.1 Sidecar Microservice 整合架構

系統維持原有 oneM2M 資料流（`Sensor → MN-CSE ↔ IN-CSE → Semantic IPE`），於 Apache Jena / SPARQL 規則引擎產出本週期觸發規則清單後，攔截直接致動請求，交由 Python Coordination Sidecar 進行統一協調，再由 Java Action Dispatcher 去重後發送 oneM2M `CIN` 控制指令。

```text
[Sensors: Temp / PIR / Humidity / Power]
                 │  (oneM2M CIN)
                 ▼
      [MN-CSE (:8282)] ◄───► [IN-CSE (:8080)]
                                    │  (Subscription Notification)
                                    ▼
                    [Semantic IPE (Java / OSGi)]
                    ├── RDF Model (Apache Jena)
                    ├── SPARQL Rule Engine  ──► 產生 Triggered Rules JSON
                    │
                    │  HTTP POST /api/v1/coordinate (localhost:8000)
                    ▼
┌────────────────────────────────────────────────────────────────────┐
│           Coordination Engine Sidecar (Python FastAPI)             │
│  1. Rule Normalization & Device-Action Aggregation                 │
│  2. Adaptive Weight Calculator  W(t) = αP + βU(t) + γF(t)          │
│  3. Conflict Graph Builder (Direct + Semantic Edges)               │
│  4. KCG-ILP Solver (PuLP / OR-Tools) + Tie-Breaking & Cooldown     │
│  5. Waiting Queue & Device State Tracker (Hysteresis / Aging)      │
└────────────────────────────────────────────────────────────────────┘
                    │  JSON Response: Selected Actions + Queued Rules
                    ▼
                    [Action Dispatcher (Java in Semantic IPE)]
                    ├── 去重與現行狀態比對（僅發送狀態有變化的指令）
                    └── HTTP POST oneM2M Control CIN ──► [Actuators]
```

### 2.2 本機服務與埠號配置

所有服務均運行於 `localhost`，不依賴外部網路連線：

| 服務名稱 | 技術實作 | 預設位址 / Port | 職責說明 |
| :--- | :--- | :--- | :--- |
| **Eclipse OM2M IN-CSE** | Java / OSGi | `http://localhost:8080` (`/webpage`) | 核心 oneM2M 資源樹管理、訂閱通知與致動器 CIN 寫入 |
| **Eclipse OM2M MN-CSE** | Java / OSGi | `http://localhost:8282` | 中繼節點，接收感測器（或虛擬感測器腳本）回報之 CIN |
| **Coordination Sidecar** | Python 3.11+ / FastAPI | `http://localhost:8000` | 提供 `/api/v1/coordinate` 決策 API，共用核心演算法 |
| **Web Demo Dashboard** | Streamlit 或 FastAPI + 單頁 HTML/JS | `http://localhost:8501` 或 `http://localhost:8000/ui` | 雙視窗展示、即時衝突圖、功率表、佇列監控與實驗圖表 |

### 2.3 建議專案目錄結構

```text
iot-semantic-coordinator/
├── coordinator/                 # 核心協調引擎（離線模擬與 OM2M 實機共用 100% 邏輯）
│   ├── models.py                # Rule, DeviceState, CoordinationRequest/Result 資料結構
│   ├── weight_engine.py         # 自適應動態權重 W(t) = αP + βU(t) + γF(t) 與安全加成
│   ├── conflict_graph.py        # 裝置-動作聚合層、直接與語意衝突圖建構 (NetworkX)
│   ├── solver.py                # KCG-ILP (PuLP/OR-Tools)、Greedy、Static Priority、FCFS
│   ├── queue_manager.py         # 等待佇列、老化更新、過期清除與冷卻時間鎖定
│   └── api.py                   # FastAPI Sidecar Server (/api/v1/coordinate)
├── simulator/                   # 離線模擬與 Baseline 實驗框架
│   ├── scenarios.py             # 情境 A~D 資料生成器（含 24h 1,440 步智慧教室資料）
│   ├── runner.py                # 批次執行 5 種 Baseline 並收集 6 項指標
│   └── plot_results.py          # 產出比較圖表 (PNG / SVG)
├── dashboard/                   # Web Demo Dashboard（含本機靜態前端資產 Local Assets）
├── om2m_integration/            # Eclipse OM2M Semantic IPE 整合模組 (Java / OSGi)
│   ├── CoordinatorClient.java   # 僅用 JDK 內建 HttpURLConnection 呼叫 Sidecar API
│   ├── ActionDispatcher.java    # 指令去重與狀態比對，發送 oneM2M Control CIN
│   └── sample_rules.sparql      # Lab 7 擴充後之 SPARQL 規則定義
├── tests/                       # 自動化單元與回歸測試（含簡報第 4、5 頁數值驗收）
└── requirements.txt             # Python 相依套件清單
```

---

## 3. 核心演算法與數學模型規格

### 3.1 規則正規化與裝置-動作聚合層 (Device-Action Aggregation)

每條觸發規則正規化為六元組：

$$R_i = (C_i, d_i, a_i, p_i, P_i, \text{crit}_i)$$

- $C_i$：觸發條件（感測數值與門檻關係）。
- $d_i$：目標裝置識別名稱（如 `AC`、`Lamp`、`Ventilation`、`Dehumidifier`、`WaterHeater`）。
- $a_i \in \{\text{ON}, \text{OFF}\}$：目標動作。
- $p_i \ge 0$：裝置額定功耗（僅當 $a_i = \text{ON}$ 時消耗功率；$a_i = \text{OFF}$ 時功耗為 `0 W`）。
- $P_i \in [0, 1]$：靜態基礎優先權。
- $\text{crit}_i \in \{\text{True}, \text{False}\}$：是否為安全/強制保護規則。

**聚合規則**：為避免同裝置同動作之多條規則重複計算功耗（例如兩條 `AC ON` 誤算為 `3,000 W`）或產生權重膨脹，所有「本時刻新觸發規則」與「等待佇列中條件仍成立之規則」須先依 $(d, a)$ 分組，合併為單一候選動作節點 $k = (d_k, a_k)$：
- **節點功耗**：$p_k = p(d_k)$ 若 $a_k = \text{ON}$，否則 $p_k = 0$。
- **節點有效權重**：
  $$W_k(t) = \max_{i \in G_k} W_i(t) + \delta \cdot \ln(|G_k|)$$
  其中 $G_k$ 為屬於節點 $k$ 的規則集合；預設 $\delta = 0$（嚴格防止規則堆疊膨脹），可選配置 $\delta = 0.05$ 以反映多規則共識。

### 3.2 自適應動態權重計算

每條規則 $i$ 在時刻 $t$ 的動態權重定義為：

$$W_i(t) = \alpha P_i + \beta U_i(t) + \gamma F_i(t), \quad \alpha + \beta + \gamma = 1$$

- **預設權重係數**：$\alpha = 0.50$、$\beta = 0.30$、$\gamma = 0.20$（須支援參數可配置以利敏感度分析）。
- **靜態優先權 $P_i \in [0, 1]$ 分層建議**：
  - 用電安全 / 過載保護：`1.00`
  - 換氣與健康：`0.85`
  - 溫濕度舒適（冷氣、除濕機）：`0.65`
  - 照明：`0.60`
  - 便利設備（熱水器等）：`0.35`
- **緊急度 $U_i(t) \in [0, 1]$**：
  $$U_i(t) = \min\left(1,\ \frac{|v_i(t) - \theta_i|}{\Delta_{i,\max}}\right)$$
  布林型感測器（如 PIR 無人/有人）固定設為 $U_i(t) = 0.5$。
- **未滿足度 / 老化因子 $F_i(t) \in [0, 1]$**：採用有界飽和指數函數，避免長期等待導致權重無限膨脹：
  $$F_i(t) = 1 - e^{-\kappa \cdot t_{\text{wait}, i}}$$
  預設 $\kappa = 0.1\ /\text{min}$（等待 10 分鐘 $F \approx 0.63$，等待 30 分鐘 $F \approx 0.95$，上限嚴格鎖定於 `1.0`）。
- **安全規則保護加成 (Safety Override)**：若 $\text{crit}_i = \text{True}$，則：
  $$W_i(t) \leftarrow W_i(t) + M_{\text{safe}}$$
  預設 $M_{\text{safe}} = 5.0$，確保任何經老化加權的便利型規則均無法覆蓋安全或過載保護規則。

### 3.3 衝突圖建構 $G = (V, E)$

- **頂點集合 $V$**：
  1. 本時刻所有活躍候選動作節點 $k = (d_k, a_k)$。
  2. **維持現狀節點 (Device State Table 整合)**：系統須維護即時裝置狀態表；凡目前處於 `ON` 狀態且未被新觸發規則覆蓋之裝置，皆納入預算考量，確保任意時刻全系統總負載 $\sum_{d \in \text{ON}} p_d \le P_{\max}$。
- **衝突邊集合 $E$**：
  1. **直接動作衝突 (Direct Conflict)**：同一裝置執行互斥動作，即 $d_u = d_v \land a_u \neq a_v$（如 `AC ON` 與 `AC OFF`）。
  2. **語意環境衝突 (Semantic / Indirect Conflict)**：依本體論或規則對照表定義之環境拮抗關係（如 `AC ON` 與 `Window OPEN`、`Heater ON` 與 `AC ON`），直接加入無向邊 $(u, v) \in E$。

### 3.4 資源感知最佳化模型 (KCG-ILP)

令二元決策變數 $y_k \in \{0, 1\}$ 表示是否選中候選動作節點 $k$：

$$\max_{y} \sum_{k \in V} W_k(t) \cdot y_k - \epsilon \sum_{k \in V} p_k \cdot y_k - \lambda \sum_{k \in V} s_k \cdot y_k$$

受限於：
1. **供電上限約束**：
   $$\sum_{k \in V} p_k \cdot y_k \le P_{\max}$$
2. **衝突圖獨立集約束**：
   $$y_u + y_v \le 1, \quad \forall (u, v) \in E$$
3. **最小停留時間冷卻鎖定 (Cooldown Lock，選配)**：若裝置 $d$ 距離上次狀態切換 `last_switch_ts` 未滿冷卻時間 $T_{\text{cool}}$，除遇 $\text{crit} = \text{True}$ 之安全規則外，鎖定維持原狀態以防止高耗能壓縮機頻繁啟停（Thrashing）。
4. **二元變數約束**：$y_k \in \{0, 1\}, \forall k \in V$。

關鍵係數定義：
- **省電平手懲罰係數 $\epsilon = 10^{-5}$**：滿足 $\epsilon \ll \frac{\min \Delta W}{P_{\max}}$，數學上嚴格保證總權重相同時自動選出總功耗較低的組合。
- **狀態切換懲罰係數 $\lambda = 0.05$**：$s_k \in \{0, 1\}$ 表示執行動作 $k$ 是否造成裝置 `ON ↔ OFF` 切換，用以抑制感測數值在門檻附近震盪造成的開關抖動。

**求解器與擴展性降級策略**：
- 預設使用 Python `PuLP` (CBC) 或 `Google OR-Tools` 求解；在智慧教室規模（$N \le 30$ 條規則）下，單次求解時間目標為 **< 10 ms**（典型 2–15 ms）。
- 當規則規模 $N > 100$ 或超過設定時間門檻時，系統須支援自動切換至 `Greedy + Local Search` 啟發式備援求解器。

### 3.5 等待佇列與動態重評機制

- **入列條件**：僅將因**供電上限不足**（而非語意衝突）而落選的規則置入 `Waiting Queue`，並記錄入列時間戳 `t_enter`。
- **重評觸發條件**：
  1. **事件驅動**：任一裝置由 `ON` 轉 `OFF` 釋放功率，或收到新感測資料時立即觸發重評。
  2. **定時驅動**：每 $\Delta t$（預設 `60 秒`）更新佇列中各規則之等待時間與 $F_i(t)$，並自動清除觸發條件已不再成立的過期規則。

---

## 4. 介面與整合規格

### 4.1 Sidecar REST API 規格

- **Endpoint**：`POST /api/v1/coordinate`
- **Content-Type**：`application/json`

**Request Schema**：
```json
{
  "timestamp": 1733804254,
  "power_budget_w": 3000,
  "current_device_states": {
    "AC": {"state": "OFF", "power_w": 1500, "last_switch_ts": 1733803000},
    "Ventilation": {"state": "ON", "power_w": 500, "last_switch_ts": 1733803600},
    "Dehumidifier": {"state": "OFF", "power_w": 800, "last_switch_ts": 1733801000},
    "Lamp": {"state": "OFF", "power_w": 300, "last_switch_ts": 1733802000},
    "WaterHeater": {"state": "OFF", "power_w": 1200, "last_switch_ts": 1733800000}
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
      "is_safety_critical": false
    }
  ]
}
```

**Response Schema**：
```json
{
  "decision_latency_ms": 4.2,
  "total_allocated_power_w": 2300,
  "selected_rules": ["R2", "R4"],
  "rejected_by_conflict": ["R1"],
  "queued_by_resource": ["R5"],
  "dispatch_commands": [
    {"target_device": "Lamp", "action": "ON"},
    {"target_device": "AC", "action": "OFF"}
  ]
}
```

### 4.2 Eclipse OM2M Semantic IPE 整合規範

1. **無第三方 OSGi 依賴**：`CoordinatorClient.java` 必須僅使用 JDK 內建 `HttpURLConnection` 與本機 Sidecar 通訊，避免破壞 Eclipse OM2M 的 OSGi Bundle 依賴解析。
2. **指令去重與狀態比對**：`ActionDispatcher.java` 須依據 `dispatch_commands` 與當前裝置狀態比對，僅於目標狀態與現行狀態不同時發送 oneM2M Control `CIN`，且同裝置同動作僅發送一次 HTTP 請求。

---

## 5. Web Demo Dashboard 功能規格

為支援現場雙視窗展示（左側 35% Eclipse OM2M UI、右側 65% Coordination Dashboard），儀表板須滿足以下規格：

1. **純本機資產載入**：所有前端函式庫（如 Chart.js、Cytoscape.js）、樣式與字體皆須為本機檔案（Local Assets），斷網狀態下可 100% 正常渲染。
2. **頂部控制列**：
   - **模式切換**：`Before: FCFS`（Lab 7 原版行為）與 `After: Proposed`（本系統）。
   - **一鍵劇本按鈕**：`[重置狀態]`、`[劇本 1：Lab 7 語意衝突]`、`[劇本 2：智慧教室 3,000 W 滿載]`、`[時間快轉 +5 分鐘]`、`[模擬關閉冷氣釋放功率]`。
   - **即時參數滑桿**：支援手動調整**溫度**與**供電上限 $P_{\max}$**（供現場 Q&A 即時重算，不可寫死結果）。
   - **備援模式開關**：隱藏/角落配置 `Mock OM2M` 核取方塊，勾選後改以模擬 HTTP Request Log 取代實際 OM2M 寫入，確保所有演算法與視覺化可獨立即時互動。
3. **核心視覺化區塊**：
   - **動態衝突圖 (Conflict Graph)**：紅點標示選中規則、白/灰點標示排除規則、紅線標示互斥衝突邊。
   - **智慧教室功率表 (Power Budget Bar)**：明確標示 `3,000 W` 紅線上限；FCFS 過載至 `4,300 W` 顯示紅燈警告，Proposed 壓在 `2,300 W` 顯示綠燈，並同步呈現 5 項家電 ON/OFF 狀態卡與單次 `Decision Latency (ms)`。
   - **Waiting Queue 與 HTTP 統計**：顯示等待佇列中各規則之 $F(t)$ 與 $W(t)$ 動態進度條，以及發送給 OM2M 的 HTTP 指令次數對比（去重前後）。
   - **實驗數據分頁 (Benchmark Tab)**：內嵌 24 小時模擬與 5 組 Baseline 比較圖表。

---

## 6. 實驗評估與驗收標準

### 6.1 五組 Baseline 消融對照

| Baseline | 衝突處理 | 資源限制 | 權重機制 | 驗證目標 |
| :--- | :---: | :---: | :---: | :--- |
| **1. FCFS (Lab 7 原版)** | 無 | 無 | 無 | 基準痛點：呈現高衝突率、過載與狀態震盪 |
| **2. Static Priority + CG** | 衝突圖 | 貪婪截斷 | 固定 $P$ | 驗證純優先權排序在資源受限下的次優解 |
| **3. Greedy ($W/p$) + CG** | 衝突圖 | 依 $W/p$ 裝入 | 固定 $P$ | 驗證啟發式貪婪與最佳化之效益差距 |
| **4. Static-Weight ILP** | 衝突圖 | KCG-ILP | 固定 $P$ | 關鍵消融：凸顯無動態權重時低權重規則飢餓現象 |
| **5. Proposed Method** | 衝突圖 | KCG-ILP + Tie-Break | 動態 $W(t)$ + 佇列 + 切換懲罰 | 驗證完整方案之衝突、省電、公平性與穩定度 |

### 6.2 四組測試情境

- **情境 A（Lab 7 語意衝突）**：環境 `32°C`、濕度 `85%`、無人、用電超限，同時觸發 R1–R4（皆針對 AC）及 R5（Lamp）。
- **情境 B（智慧教室 3,000 W 滿載）**：同時觸發 5 條開啟規則（R1 冷氣 1,500 W、R2 換氣 500 W、R3 除濕機 800 W、R4 照明 300 W、R5 熱水器 1,200 W，總需求 `4,300 W`）。
- **情境 C（24 小時動態模擬）**：步長 1 分鐘、共 `1,440` 時間步，模擬智慧教室全天溫濕度、人流與用電波動。
- **情境 D（可擴展性壓力測試）**：隨機生成 $N \in \{5, 10, 20, 50, 100\}$ 條規則與衝突邊，量測決策延遲曲線。

### 6.3 六項評估指標定義

1. **Conflict Rate (%)**：$\frac{\text{同一決策週期內對同裝置發送互斥指令次數}}{\text{總觸發規則次數}} \times 100\%$。
2. **Decision Latency (ms)**：接收觸發規則清單至產出最終控制指令之平均與 P95 耗時。
3. **State Switching (次/小時)**：模擬期間所有致動器發生 `ON ↔ OFF` 切換之總次數。
4. **Rule Satisfaction (%)**：$\frac{\text{有效時間內獲執行之非衝突規則數}}{\text{總非衝突有效觸發規則數}} \times 100\%$。
5. **Resource Utilization (%) & Overload Count**：於總需求 $> P_{\max}$ 時段之平均 $\frac{\text{實際分配功率}}{P_{\max}} \times 100\%$，並統計過載違規次數。
6. **Waiting Time (ticks / 分鐘)**：佇列規則自入列至執行之平均等待時間與最大等待時間 (Max Waiting Time)。

### 6.4 關鍵數值驗收標準 (Acceptance Criteria)

自動化測試套件 (`pytest`) 與現場 Demo 必須全部通過以下驗收條件：

| 驗收項目 | 預期結果 |
| :--- | :--- |
| **AC-1：情境 A (Before vs After)** | `FCFS` 送出 5 次 HTTP 請求且 AC 發生互斥閃爍；`Proposed` 選出 `{R2, R3, R5}`（總權重 `15`）、衝突率 `0%`，去重後僅發送 `2` 次 HTTP 指令（`AC OFF`、`Lamp ON`）。 |
| **AC-2：情境 B (3,000 W 上限與平手決策)** | 總需求 `4,300 W` 下，`Proposed` 精準選出 `{R1, R2, R4}`（總權重 `24`、總功率 `2,300 W`），嚴格優於同分 `24` 但耗電 `2,800 W` 之 `{R2, R3, R4, R5}`；`{R3, R5}` 進入 Waiting Queue。 |
| **AC-3：情境 B 動態調參 (2,000 W 上限)** | 將供電上限調整為 `2,000 W` 重算，系統選出 `{R2 換氣 500 W, R3 除濕機 800 W, R4 照明 300 W}`（總功率 `1,600 W`、總權重 `21`），冷氣進入 Waiting Queue。 |
| **AC-4：情境 C / 劇本 3 (老化與功率釋放)** | 時間快轉後佇列規則之 $F(t)$ 與 $W(t)$ 單調上升且不超過安全規則權重；冷氣關閉釋放 `1,500 W` 後，系統自動重評並啟動 `R5` 與 `R3`，總功率達 `2,800 W / 3,000 W`。 |
| **AC-5：效能與安全底線** | 所有情境中 `Proposed` 之 Conflict Rate = `0%`、Overload Count = `0`；$N \le 30$ 時平均 Decision Latency `< 10 ms`；同動作多規則不重複計算功耗。 |
