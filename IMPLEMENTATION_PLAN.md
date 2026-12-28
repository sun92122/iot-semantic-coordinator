# 物聯網專案深度分析與實作規劃書
## Resource-Aware Semantic Rule Coordination Using Conflict Graphs in oneM2M IoT Systems

- **專案團隊**：洪嘉妤、薛皓陽、蔡皓宇
- **技術核心**：Eclipse OM2M、Semantic IPE (Apache Jena / SPARQL)、Conflict Graph、Knapsack with Conflict Graph (KCG-ILP)
- **文件用途**：針對 Proposal 簡報進行技術深度診斷、數學模型補強、系統整合架構設計，以及可落地的短期實作與實驗規劃。

---

## 1. Proposal 深度分析與關鍵技術診斷

### 1.1 方案核心優勢
1. **架構侵入性低**：不修改 oneM2M 標準規格，僅在 `Semantic IPE` 決策層擴充協調機制，符合標準相容性與短期專案可行性。
2. **問題建模精準**：從 Lab 7 的語意規則 ON/OFF 互斥問題出發，自然延伸至智慧教室供電上限（3,000 W），將問題從「最大權重獨立集 (MWIS)」升級為「帶衝突圖的背包問題 (Knapsack with Conflict Graph, KCG)」，具備學術深度與工程價值。
3. **開發路線務實**：先以 Python 建立單一資源（供電）模擬驗證，再整合回 Eclipse OM2M Semantic IPE，能有效隔離除錯風險。

### 1.2 實作前必須解決的 6 個潛在技術盲點

| 編號 | 潛在盲點 | 問題說明（以簡報內容為例） | 建議修正方案 |
| :--- | :--- | :--- | :--- |
| **1** | **同動作規則重複計算功耗與權重膨脹** | 簡報第 4 頁中，`R2 (AC OFF, W=4)` 與 `R3 (AC OFF, W=8)` 無衝突且同時入選，總權重為 12。若套用到第 5 頁功耗模型，當兩條規則同時觸發 `AC ON (1,500 W)` 時，若以「規則」為單位計算功耗，會誤算成 3,000 W；且多條低權重規則疊加可能壓過高優先權規則。 | 加入**「裝置-動作聚合層 (Device-Action Aggregation)」**：以 `(Device, Action)` 為決策單元，功耗僅計算一次；同動作多規則之權重採 `max(w)`（防膨脹）或受限加權 `max(w) + δ·bonus`（保留共識度），並由 Action Dispatcher 去重發送。 |
| **2** | **未區分「既有開啟裝置」與「新觸發規則」功耗** | 簡報第 5 頁以靜態快照計算 $\sum p_i x_i \le 3000\text{ W}$。但在連續時間運作下，若上一時刻冷氣已開啟 (1,500 W)，本時刻僅觸發照明規則 (300 W)，可用功率預算應扣除既有負載，而非重新由 3,000 W 起算。 | 維護系統**即時裝置狀態表 (Device State Table)**。每次協調時考量所有「維持開啟 + 新觸發開啟」的總功耗，確保任意時刻 $\sum_{d \in \text{ON}} p_d \le P_{\max}$。 |
| **3** | **同分時的省電偏好未寫入目標函數** | 簡報第 5 頁指出 `{R1, R2, R4}` (2,300 W) 與 `{R2, R3, R4, R5}` (2,800 W) 權重同為 24 時取較省電者，但原目標函數 $\max \sum w_i x_i$ 無法保證求解器選出較省電解。 | 在目標函數加入極小功耗懲罰項：$\max \sum w_k y_k - \epsilon \sum p_k y_k$（其中 $\epsilon \ll \frac{\min \Delta w}{P_{\max}}$，例如 $\epsilon = 10^{-5}$），數學上嚴格保證同權重時選最省電組合。 |
| **4** | **狀態反覆切換 (Thrashing) 缺少防制機制** | 簡報第 6 頁將 `State Switching` 列為指標，但若感測數值在臨界值（如 29.9°C ↔ 30.1°C）震盪，或等待佇列權重隨時間上升，仍可能導致冷氣與熱水器頻繁輪流開關。 | 引入**最小停留時間 (Minimum Dwell Time / Cooldown)** 或在目標函數加入**狀態切換懲罰項** $-\lambda \cdot \mathbb{I}(a_d(t) \neq a_d(t-1))$，保護高耗能壓縮機類裝置。 |
| **5** | **Baseline 中 `ILP` 與 `Proposed Method` 定位重疊** | 簡報第 6 頁將 `ILP` 單獨列為 Baseline，但未明確說明 Proposed Method 的求解器為何。若兩者皆用 ILP 求解，評審會質疑比較基準不清。 | 重新定義嚴謹的消融對照 (Ablation Study)：將 `ILP` 明確界定為 **Static-Weight ILP（固定權重 + 衝突圖 + 資源限制）**，藉此凸顯 Proposed Method 加入**動態自適應權重與等待佇列**後在 Waiting Time 與 Rule Satisfaction 上的優勢。 |
| **6** | **Java (OM2M) 與 Python 求解器的整合落差** | Eclipse OM2M 與 Apache Jena 皆為 Java/OSGi 架構，若在 Java 內重寫最佳化模型或綁定原生求解器，開發與除錯成本極高。 | 採用 **Sidecar Microservice 模式**：Python 實作協調核心並以 FastAPI 暴露本地 REST API (`localhost:8000`)；Java Semantic IPE 僅需在 SPARQL 觸發後發出一次 HTTP POST 取得協調結果，模擬與實機共用 100% 核心程式碼。 |

---

## 2. 系統架構與整合設計

### 2.1 整體架構（Sidecar 整合模式）

維持原有 `Sensor → MN-CSE ↔ IN-CSE → Semantic IPE (Apache Jena / SPARQL)` 流程，僅在 SPARQL 查詢出「本週期觸發規則清單」後，攔截原本直接發送給致動器的控制請求，改交由 Python Coordination Service 決策：

```text
[Sensors: Temp / PIR / Humidity / Power]
                 │  (oneM2M CIN)
                 ▼
      [MN-CSE] ◄───► [IN-CSE]
                        │  (Subscription Notification)
                        ▼
        [Semantic IPE (Java / OSGi)]
        ├── RDF Model (Apache Jena)
        ├── SPARQL Rule Engine  ──► 產生 Triggered Rules JSON
        │
        │  HTTP POST /api/v1/coordinate (localhost:8000)
        ▼
┌────────────────────────────────────────────────────────┐
│       Coordination Engine Sidecar (Python FastAPI)     │
│  1. Rule Normalization & Device-Action Aggregation     │
│  2. Adaptive Weight Calculator  W(t) = αP + βU + γF    │
│  3. Conflict Graph Builder (Direct + Semantic Edges)   │
│  4. KCG-ILP Solver (PuLP / OR-Tools) + Tie-Breaking    │
│  5. Waiting Queue & State Tracker (Hysteresis/Aging)   │
└────────────────────────────────────────────────────────┘
        │  JSON Response: Selected Actions + Queued Rules
        ▼
        [Action Dispatcher (Java in Semantic IPE)]
        ├── 去重與狀態比對（僅發送狀態有變化的指令）
        └── HTTP POST oneM2M Control CIN ──► [Actuators: AC / Lamp / Fan...]
```

### 2.2 Sidecar REST API 介面規格

**Endpoint**：`POST /api/v1/coordinate`

**Request JSON（由 Java Semantic IPE 發送）**：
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
    },
    {
      "rule_id": "R3",
      "target_device": "AC",
      "action": "OFF",
      "base_priority": 1.0,
      "sensor_value": 3200.0,
      "threshold": 3000.0,
      "max_deviation": 1000.0,
      "is_safety_critical": true
    }
  ]
}
```

**Response JSON（回傳給 Action Dispatcher）**：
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

---

## 3. 數學模型與演算法詳細設計

### 3.1 規則正規化與裝置-動作聚合
每條規則正規化為六元組：
$$R_i = (C_i, d_i, a_i, p_i, P_i, \text{crit}_i)$$
分別代表觸發條件、目標裝置 $d_i$、動作 $a_i \in \{\text{ON}, \text{OFF}\}$、裝置功耗 $p_i$（僅在 $a_i = \text{ON}$ 時消耗功率，$a_i = \text{OFF}$ 功耗為 0）、基礎優先權 $P_i \in [0,1]$、以及是否為安全/強制規則 $\text{crit}_i$。

**聚合機制**：將所有「本時刻觸發規則」與「等待佇列中條件仍成立的規則」依 $(d, a)$ 分組，形成候選動作節點 $k = (d_k, a_k)$：
- 節點功耗：$p_k = p(d_k)$ 若 $a_k = \text{ON}$，否則 $p_k = 0$。
- 節點有效權重：$W_k(t) = \max_{i \in G_k} W_i(t) + \delta \cdot \ln(|G_k|)$（預設 $\delta = 0$ 防止規則堆疊；若希望反映多條規則共識，可設小係數如 $\delta = 0.05$ 並於實驗中說明）。

### 3.2 自適應動態權重設計
針對每條規則 $i$ 在時刻 $t$ 的權重：
$$W_i(t) = \alpha P_i + \beta U_i(t) + \gamma F_i(t), \quad \alpha + \beta + \gamma = 1$$
建議預設參數：$\alpha = 0.50, \beta = 0.30, \gamma = 0.20$（後續可進行敏感度分析）。

1. **靜態優先權 $P_i \in [0, 1]$**：依業務等級分層（例如：用電安全/過載 = 1.0、換氣與健康 = 0.85、溫濕度舒適 = 0.65、照明 = 0.60、熱水器等便利設備 = 0.35）。
2. **緊急度 $U_i(t) \in [0, 1]$**：衡量環境數值偏離門檻的程度：
   $$U_i(t) = \min\left(1,\ \frac{|v_i(t) - \theta_i|}{\Delta_{i,\max}}\right)$$
   （例：冷氣門檻 30°C、$\Delta_{\max} = 10^\circ\text{C}$，32°C 時 $U = 0.2$，38°C 時 $U = 0.8$；布林感測器如 PIR 無人則設為定值 $U = 0.5$。）
3. **未滿足度 / 老化因子 $F_i(t) \in [0, 1]$**：防止低優先權規則在等待佇列中無限飢餓，採有界飽和函數避免權重無限暴增而壓過安全規則：
   $$F_i(t) = 1 - e^{-\kappa \cdot t_{\text{wait}, i}}$$
   （例：設 $\kappa = 0.1/\text{min}$，等待 10 分鐘後 $F \approx 0.63$，等待 30 分鐘後 $F \approx 0.95$。）
4. **安全規則保護**：若 $\text{crit}_i = \text{True}$（如用電超限強制關閉），賦予顯著權重加成 $W_i(t) \leftarrow W_i(t) + M_{\text{safe}}$（例如 $+5.0$），確保任何等待中的便利規則都不會覆蓋安全規則。

### 3.3 衝突圖建構 (Conflict Graph $G = (V, E)$)
- **頂點集合 $V$**：所有活躍的候選動作節點 $k = (d_k, a_k)$，外加目前處於 `ON` 狀態且未被觸發規則覆蓋的「維持現狀節點」（供功率預算控管）。
- **邊集合 $E$**（兩類衝突）：
  1. **直接動作衝突 (Direct Conflict)**：同一裝置執行互斥動作，即 $d_u = d_v \land a_u \neq a_v$（如 `AC ON` 與 `AC OFF`）。
  2. **語意環境衝突 (Semantic / Indirect Conflict，加分擴充)**：由本體論 (Ontology) 或規則表定義之環境拮抗關係（如 `AC ON` 與 `Window OPEN`、`Heater ON` 與 `AC ON`），直接加入邊 $(u, v) \in E$，無須改動求解器結構。

### 3.4 資源感知最佳化模型 (KCG-ILP)
令決策變數 $y_k \in \{0, 1\}$ 表示是否執行候選動作節點 $k$。完整整數線性規劃如下：

$$\max_{y} \sum_{k \in V} W_k(t) \cdot y_k - \epsilon \sum_{k \in V} p_k \cdot y_k - \lambda \sum_{k \in V} s_k \cdot y_k$$

受限於：
1. **供電上限限制**：
   $$\sum_{k \in V} p_k \cdot y_k \le P_{\max}$$
2. **語意衝突限制**：
   $$y_u + y_v \le 1, \quad \forall (u, v) \in E$$
3. **最小停留時間鎖定 (Cooldown Lock，選配)**：若裝置 $d$ 剛切換狀態且未滿冷卻時間 $T_{\text{cool}}$，除非有 $\text{crit} = \text{True}$ 的安全規則觸發，否則鎖定其維持原狀態。
4. **二元變數限制**：$y_k \in \{0, 1\}, \forall k \in V$。

其中：
- $\epsilon = 10^{-5}$：確保權重相同時自動選擇總功耗較低的方案（完全滿足簡報第 5 頁需求）。
- $s_k \in \{0, 1\}$：若執行動作 $k$ 會造成裝置狀態切換（ON↔OFF）則為 1，否則為 0；$\lambda$（如 $0.05$）為切換懲罰係數，抑制無謂的開關抖動。

### 3.5 等待佇列與動態重評機制
- **入列條件**：因資源上限（非語意衝突）而未被選中的規則進入 `Waiting Queue`，記錄入列時間 $t_{\text{enter}}$。
- **重評觸發**：
  1. **事件驅動**：任一裝置釋放功率（由 ON 轉 OFF）或有新感測資料進入時立即重評。
  2. **定時驅動**：每 $\Delta t$（如 60 秒）更新佇列中規則的 $F_i(t)$，並清除條件已不再成立（如溫度已自然下降）的過期規則。
- **求解器效能考量**：智慧教室規模（$N \le 30$ 條規則）使用 Python `PuLP` (CBC) 或 `Google OR-Tools` 求解 KCG-ILP，單次求解時間通常在 **2–15 ms** 內，遠低於 IoT 網路傳輸延遲；若規模放大至 $N > 100$，可於程式內建 `Greedy + Local Search` 作為超時備援 (Fallback)。

---

## 4. 實驗評估與驗證設計

### 4.1 修正後的 Baseline 對照矩陣

| 方法名稱 | 衝突處理 | 資源限制 | 權重機制 | 設計目的（對照意義） |
| :--- | :---: | :---: | :---: | :--- |
| **1. FCFS (Lab 7 原版)** | 無 | 無 | 無 | 呈現缺乏協調時的衝突率、超載率與狀態震盪基準 |
| **2. Static Priority + CG** | 衝突圖 | 貪婪截斷 | 固定 $P$ | 驗證僅做優先權排序在資源受限下的次優解問題 |
| **3. Greedy ($W/p$) + CG** | 衝突圖 | 依 $W/p$ 裝入 | 固定 $P$ | 驗證啟發式貪婪演算法與最佳解之間的效益落差 |
| **4. Static-Weight ILP** | 衝突圖 | KCG-ILP | 固定 $P$ | **關鍵消融基準**：驗證無動態權重時低權重規則的飢餓現象 |
| **5. Proposed Method** | 衝突圖 | KCG-ILP + Tie-Break | 動態 $W(t)$ + 佇列 + 懲罰 | 驗證完整方案在衝突、省電、等待時間與穩定度上的綜合優勢 |

### 4.2 測試情境規劃
1. **情境 A（Lab 7 語意衝突驗證）**：復現簡報第 2、4 頁情境（32°C、濕度 85%、無人、用電超限），驗證衝突率由高降至 **0%** 且無重複 HTTP 請求。
2. **情境 B（智慧教室供電上限驗證）**：復現簡報第 5 頁 5 規則總需 4,300 W > 3,000 W 情境，驗證 KCG-ILP 精準選出 `{R1, R2, R4}` (2,300 W, 權重 24) 且滿足省電 Tie-breaking。
3. **情境 C（24 小時模擬動態負載與飢餓測試）**：以 1 分鐘為步長（共 1,440 步），模擬智慧教室一整天的溫度、濕度、人流與用電波動，觀察低優先權規則（如熱水器）的等待時間與整體狀態切換次數。
4. **情境 D（可擴展性壓力測試）**：隨機生成 $N \in \{5, 10, 20, 50, 100\}$ 條規則與衝突邊，量測並繪製 Decision Latency 曲線，驗證即時性。

### 4.3 評估指標精確定義
1. **Conflict Rate (%)**：$\frac{\text{同一決策週期內對同裝置發送互斥指令的次數}}{\text{總觸發規則次數}} \times 100\%$（Proposed 應為 0%）。
2. **Decision Latency (ms)**：從接收觸發規則清單至產出最終控制指令清單的平均與 P95 耗時。
3. **State Switching (次/小時)**：模擬期間所有致動器發生 `ON → OFF` 或 `OFF → ON` 切換的總次數。
4. **Rule Satisfaction (%)**：$\frac{\text{在有效時間內獲得執行的非衝突規則數}}{\text{總非衝突有效觸發規則數}} \times 100\%$。
5. **Resource Utilization (%)**：在系統有等待需求（總需求 $> P_{\max}$）的時段內，平均 $\frac{\text{實際分配功率}}{P_{\max}} \times 100\%$（同時須記錄過載違規次數 `Overload Count`）。
6. **Waiting Time (ticks / 分鐘)**：因資源不足進入等待佇列的規則，從入列至最終被執行的平均等待時間與最大等待時間 (Max Waiting Time)。

---

## 5. 實作藍圖、專案結構與 4 週排程

### 5.1 建議技術棧
- **協調引擎與模擬器 (Python 3.11+)**：`PuLP`（內建 CBC 求解器，安裝最簡單）或 `ortools`、`networkx`（衝突圖建立與視覺化）、`fastapi` + `uvicorn`（Sidecar API）、`pandas` + `matplotlib`（實驗數據分析與繪圖）、`pytest`（單元測試）。
- **oneM2M 實機環境 (Java)**：Eclipse OM2M (IN-CSE / MN-CSE)、Apache Jena (Semantic IPE)、Java `HttpClient`（呼叫 Python Sidecar）。

### 5.2 建議專案目錄結構
```text
iot-semantic-coordinator/
├── coordinator/                 # 核心協調引擎（模擬與 OM2M 共用）
│   ├── models.py                # Rule, DeviceState, CoordinationResult 資料結構
│   ├── weight_engine.py         # W(t) = αP + βU(t) + γF(t) 計算模組
│   ├── conflict_graph.py        # 裝置聚合、直接/語意衝突圖建構 (NetworkX)
│   ├── solver.py                # KCG-ILP (PuLP), Greedy, Static Priority, FCFS 求解器
│   ├── queue_manager.py         # 等待佇列、老化更新、過期清理與冷卻鎖定
│   └── api.py                   # FastAPI Sidecar Server (/api/v1/coordinate)
├── simulator/                   # 離線模擬與基準線實驗
│   ├── scenarios.py             # 情境 A~D 資料生成器（24h 智慧教室資料）
│   ├── runner.py                # 批次執行 5 種 Baseline 並收集 6 項指標
│   └── plot_results.py          # 自動產出報告用比較圖表 (PNG/SVG)
├── om2m_integration/            # Eclipse OM2M Semantic IPE 整合模組
│   ├── CoordinatorClient.java   # Java HTTP Client 呼叫 Sidecar API
│   ├── ActionDispatcher.java    # 去重並發送 oneM2M CIN 控制指令
│   └── sample_rules.sparql      # Lab 7 擴充後的 SPARQL 規則範例
├── tests/                       # 單元測試（驗證簡報第 4、5 頁數值案例）
└── requirements.txt
```

### 5.3 四週短期衝刺排程與 3 人團隊分工

建議 3 位成員（洪嘉妤、薛皓陽、蔡皓宇）依專長認領 **Role A（最佳化與演算法）**、**Role B（模擬評估與文獻分析）**、**Role C（OM2M 整合與系統 Demo）**：

| 週次 | 階段目標 | 關鍵交付成果 (Milestones) | 建議分工 |
| :--- | :--- | :--- | :--- |
| **Week 1** | **核心模型實作與單測驗證** | 完成 `models.py`、`conflict_graph.py`、`solver.py`，通過簡報第 4 頁（MWIS=15）與第 5 頁（KCG=24, 2300W）自動化測試。完成初步文獻查重。 | **Role A**：KCG-ILP 求解器與衝突圖<br>**Role B**：文獻查重與 24h 模擬資料設計<br>**Role C**：確認 Lab 7 OM2M 環境可正常啟動並記錄 SPARQL 輸出格式 |
| **Week 2** | **動態權重、佇列與 Baseline 實驗** | 完成 `weight_engine.py`、`queue_manager.py` 與 5 組 Baseline；跑完情境 A–D 實驗並產出 6 項指標對比圖表。 | **Role A**：動態權重、冷卻機制與壓力測試<br>**Role B**：完成模擬器與 5 組 Baseline 數據圖表<br>**Role C**：實作 FastAPI Sidecar API 並定義 JSON 介面 |
| **Week 3** | **Eclipse OM2M Semantic IPE 整合** | 在 Semantic IPE 串接 `CoordinatorClient.java` 與 `ActionDispatcher.java`，完成感測資料輸入 → SPARQL → Sidecar → 致動器控制的端對端打通。 | **Role A**：協助調整權重參數 $(\alpha, \beta, \gamma, \lambda)$ 與除錯<br>**Role B**：撰寫實驗結果分析與消融討論<br>**Role C**：完成 Java Semantic IPE 整合與實機/虛擬致動器 Demo 錄影 |
| **Week 4** | **期末報告、簡報與 Demo 演練** | 整合系統架構圖、實驗圖表、衝突圖視覺化與 Live Demo 腳本，完成期末報告與簡報彩排。 | **全體共同**：文件統整、簡報製作與 Q&A 演練（特別準備「同動作去重」、「與靜態 ILP 差異」、「即時延遲」等提問） |

### 5.4 文獻查重建議關鍵字（補強簡報備註待辦事項）
建議於 Google Scholar / IEEE Xplore 搜尋以下關鍵字，以明確定位本專案的差異化貢獻：
- `"rule conflict" AND ("IoT" OR "smart home") AND "conflict graph"`
- `"oneM2M" AND "semantic" AND ("rule" OR "conflict resolution")`
- `"Knapsack with Conflict Graph" OR "Disjunctively Constrained Knapsack" AND "IoT"`
- `"resource-aware" AND "trigger-action" AND "conflict resolution"`

### 5.5 專案風險與應變計畫
1. **風險一：OM2M OSGi 套件編譯或依賴問題卡關**
   - *應變*：Sidecar API 僅需最基礎的 Java `HttpURLConnection`（JDK 內建，無須額外引入第三方 JAR 到 OSGi Bundle），大幅降低 OSGi 依賴衝突風險。
2. **風險二：動態權重參數 $(\alpha, \beta, \gamma)$ 難以說服評審**
   - *應變*：在 Week 2 進行簡短的參數敏感度測試（如比較「偏重優先權」vs「偏重公平性」的等待時間與滿足率曲線），以數據佐證參數選擇。
3. **風險三：短期內無法取得實體智慧教室電表與家電**
   - *應變*：利用 oneM2M 的虛擬感測器腳本（Python 定時 POST 模擬感測資料至 MN-CSE）搭配儀表板／日誌呈現致動器狀態與即時總功率，即可完整展示端對端整合效果。
