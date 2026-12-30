# 專案技術規格書 (`spec.md`)
## Resource-Aware Semantic Rule Coordination Using Conflict Graphs in oneM2M IoT Systems

- **文件版本**：2.0
- **參考文件**：[README.md](README.md)、[agent.md](agent.md)
- **授權條款**：[MIT License](LICENSE)
- **技術棧**：Eclipse OM2M (`IN-CSE` / `MN-CSE`)、Apache Jena / SPARQL Semantic IPE、Conflict Graph (`NetworkX`)、KCG-ILP (`OR-Tools CBC` / `PuLP`)、Python 3.12 / FastAPI Sidecar、Offline-First Static Web Dashboard、Pure JDK 8 Integration

---

## 1. 系統目標與範疇

本專案在不修改 oneM2M 核心標準與 Eclipse OM2M 核心 OSGi Bundle 的前提下，於語意規則推理與致動層之間導入**資源感知語意規則協調機制 (Resource-Aware Semantic Rule Coordination)**，解決多條語意規則並發觸發時的四項核心問題：

1. **語意與直接衝突消解**：消除同一裝置並發互斥指令（如 `AC ON` 與 `AC OFF`）及跨裝置環境拮抗動作（如 `AC ON` 與 `Window OPEN`、`Heater ON` 與 `AC ON`），將系統衝突率降至 **0%**。
2. **供電上限約束與省電平手決策**：在系統總供電上限（預設 `3,000 W`）下，結合即時裝置狀態表與帶衝突圖背包整數線性規劃（KCG-ILP）最大化規則總權重；同分時透過微量功耗懲罰項嚴格偏好低功耗組合。
3. **動態公平性與安全優先**：透過自適應動態權重與有界等待老化函數避免低優先權規則飢餓，並以安全權重加成確保安全與過載保護規則絕不被覆寫。
4. **單一真相與雙模式整合**：離線模擬器、實機 Eclipse OM2M 雙路徑整合（Java Semantic IPE 與 oneM2M Subscription Webhook）及本機 Sidecar Web 介面共用 `coordinator/` 核心決策引擎；同時提供數值一致的純瀏覽器靜態引擎支援 GitHub Pages 託管。

---

## 2. 系統架構與部署拓撲

### 2.1 雙路徑整合架構（Single Source of Truth）

系統同時支援兩種對接既有 Eclipse OM2M 環境的路徑，皆匯流至同一套 `CoordinationEngine`：

```text
[Sensors: Temp / Humidity / Occupancy / Illuminance / CO2 / TotalPower / WaterTemp]
                                │  (oneM2M m2m:cin, ty=4)
                                ▼
                    [MN-CSE (:8282/~/mn-cse/mn-name)]
                    └── Sensors (AE) / <Sensor>/DATA
                          │             │
            RemoteCSE 註冊│             │ [路徑 B] SUB (ty=23) → m2m:sgn Webhook
                          ▼             ▼ (POST /api/v1/om2m/notify)
       [IN-CSE (:8080/~/in-cse/in-name)]
       ├── Actuators (AE) / <Device>/DATA ◄──────────────────────────┐
       └── (選用) [Semantic IPE (Java 8 / OSGi)]                      │
            ├── CoordinatorClient.java (HttpURLConnection)           │
            ├── SemanticIpeBridge.java (SPARQL 轉換 + 降級保護)       │
            └── ActionDispatcher.java  (去重 + 狀態差異抑制)          │
                          │                                          │
                          │ [路徑 A] POST /api/v1/coordinate         │
                          ▼                                          │
┌────────────────────────────────────────────────────────────────────┤
│       Coordination Engine Sidecar (Python 3.12 / FastAPI :8000)    │
│  1. OM2MConfig (.env / 環境變數 / 執行期 API 組態管理)              │
│  2. OM2MBridge (vrq 交握、感測解析、規則評估與狀態同步)             │
│  3. Device-Action Aggregation (同裝置同動作去重，功率僅計一次)      │
│  4. Adaptive Weight Engine  W(t) = αP + βU(t) + γF(t) + M_safe     │
│  5. Conflict Graph Builder (直接衝突 + 語意衝突, NetworkX)          │
│  6. KCG-ILP Solver (OR-Tools CBC / PuLP) + Greedy Fallback (N>100) │
│  7. Waiting Queue & Cooldown Lock (老化、過期清除、防抖動)          │
└────────────────────────────────────────────────────────────────────┘
```

- **路徑 A（Java Semantic IPE → Sidecar REST）**：適用於已在 Eclipse OM2M 內執行 Apache Jena / SPARQL 規則推理之環境，透過純 JDK 8 模組呼叫 `POST /api/v1/coordinate` 並回寫 `Actuators/*/DATA`。
- **路徑 B（oneM2M Subscription Webhook）**：無須重新打包 OM2M OSGi JAR；僅需於 `MN-CSE` 感測容器註冊標準 `SUB` (`ty=23`)，由 Sidecar 的 `POST /api/v1/om2m/notify` 接收 `m2m:sgn` 並完成協調與致動回寫。

### 2.2 本機服務與連接埠配置

| 服務名稱 | 技術實作 | 預設位址 / Port | 職責說明 |
| :--- | :--- | :--- | :--- |
| **Eclipse OM2M IN-CSE** | Java / OSGi | `http://localhost:8080/~/in-cse/in-name` | 核心 oneM2M 資源樹管理、致動器 `CIN` 寫入與選用 Semantic IPE |
| **Eclipse OM2M MN-CSE** | Java / OSGi | `http://localhost:8282/~/mn-cse/mn-name` | 中繼節點，承接感測器 `CIN` 與選用 `SUB` 訂閱通知 |
| **Coordination Sidecar** | Python 3.12 / FastAPI | `http://localhost:8000` | 協調決策 API、OM2M Webhook Bridge 與 `/ui` 即時儀表板 |
| **Static Web Mode** | HTML / CSS / JS (`docs/`) | GitHub Pages 或本機靜態伺服器 | 內建純 JS 精確 KCG-ILP 引擎（`static_engine.js`），免後端獨立運作 |

### 2.3 專案目錄結構

```text
.
├── .env.example                     # Eclipse OM2M 連線組態範本
├── .github/workflows/deploy-pages.yml
├── coordinator/                     # 核心決策引擎（Single Source of Truth）
│   ├── models.py                    # Pydantic 資料結構與 REST API 契約
│   ├── weight_engine.py             # 自適應動態權重與安全加成計算
│   ├── conflict_graph.py            # 裝置-動作聚合層與衝突圖建構 (NetworkX)
│   ├── solver.py                    # KCG-ILP (OR-Tools CBC / PuLP)、基線 1–4 與 Fallback
│   ├── queue_manager.py             # 等待佇列、老化、過期清除、冷卻鎖與 ActionDispatcherPy
│   ├── om2m_config.py               # 可組態 IN-CSE / MN-CSE 設定層
│   ├── om2m_bridge.py               # oneM2M HTTP 工具、連線探測與 m2m:sgn Webhook Bridge
│   └── api.py                       # FastAPI Sidecar Server 與 Dashboard 路由
├── simulator/                       # 離線基準評估框架
│   ├── scenarios.py                 # 基準情境 A–D（含 24h / 1,440 步）與邊界情境 3–5
│   ├── runner.py                    # 5 組 Baseline × 6 項指標批次執行器
│   ├── plot_results.py              # 圖表生成器 (PNG / SVG)
│   └── results/                     # benchmark_summary.json、benchmark_metrics.csv、figures/
├── dashboard/                       # Offline-first 互動式 Web 介面（零外部 CDN）
│   ├── app.py                       # 啟動入口（支援 --port）
│   └── static/                      # HTML/CSS/JS、vendor/、static_engine.js、presenter.html
├── docs/                            # GitHub Pages 靜態建置產物（由 build-pages 產生）
├── scripts/
│   ├── build_gh_pages.py            # 建置 docs/ 靜態部署包（含 .nojekyll、data/、figures/）
│   ├── om2m_bootstrap.py            # 冪等 OM2M 診斷與初始化 CLI（om2m-check / om2m-init）
│   └── om2m_sensor_sim.py           # 虛擬感測器 m2m:cin 注入 CLI（om2m-sim）
├── om2m_integration/                # 純 JDK 8 Eclipse OM2M 整合模組（零第三方 JAR）
│   ├── CoordinatorClient.java       # 純 HttpURLConnection 用戶端與內建 JSON 解析器
│   ├── ActionDispatcher.java        # 可組態端點去重與狀態差異抑制發送器
│   ├── SemanticIpeBridge.java       # SPARQL 結果列轉換、/la 讀取與斷線安全降級轉接器
│   ├── sample_rules.sparql          # Apache Jena SPARQL 規則範例
│   └── Om2mIntegrationSelfTest.java # 離線與 --live 整合自我測試
├── tests/                           # pytest 黃金回歸、API 契約、OM2M 整合與規範檢查測試
├── main.py                          # Sidecar 啟動腳本入口
├── pyproject.toml                   # uv 專案設定與 CLI scripts 註冊
├── requirements.txt                 # pip 相容相依清單
├── LICENSE                          # MIT License
├── README.md
├── spec.md                          # 本技術規格書
└── agent.md                         # 工程規範與不變量指南
```

---

## 3. 核心演算法與數學模型規格

### 3.1 規則正規化與裝置-動作聚合層 (Device-Action Aggregation)

每條觸發規則正規化為六元組：

$$R_i = (C_i, d_i, a_i, p_i, P_i, \text{crit}_i)$$

- $C_i$：觸發條件（感測數值與門檻關係）。
- $d_i$：目標裝置識別名稱（預設涵蓋 `AC`、`Ventilation`、`Dehumidifier`、`Lamp`、`WaterHeater`、`Window`、`Heater`）。
- $a_i \in \{\text{ON}, \text{OFF}, \text{OPEN}, \text{CLOSE}\}$：目標動作。
- $p_i \ge 0$：裝置額定功耗（僅當 $a_i = \text{ON}$ 時消耗功率；`OFF`、`OPEN`、`CLOSE` 功耗為 `0 W`）。
- $P_i \in [0, 1]$：靜態基礎優先權。
- $\text{crit}_i \in \{\text{True}, \text{False}\}$：是否為安全 / 過載保護規則。

**聚合規則**：所有「本時刻新觸發規則」與「等待佇列中條件仍成立之規則」先依 $(d, a)$ 分組為單一候選節點 $k = (d_k, a_k)$：
- **節點功耗**：$p_k = p(d_k)$ 若 $a_k = \text{ON}$，否則 $p_k = 0$（杜絕雙重觸發 `AC ON` 重複計費為 `3,000 W`）。
- **節點有效權重**：
  $$W_k(t) = \max_{i \in G_k} W_i(t) + \delta \cdot \ln(|G_k|)$$
  其中 $G_k$ 為屬於節點 $k$ 的規則集合；預設 $\delta = 0$（防止規則堆疊膨脹），可選配置 $\delta > 0$ 反映多規則共識。

### 3.2 自適應動態權重計算

每條規則 $i$ 在時刻 $t$ 的動態權重定義為：

$$W_i(t) = \alpha P_i + \beta U_i(t) + \gamma F_i(t), \quad \alpha + \beta + \gamma = 1$$

- **預設係數**：$\alpha = 0.50$、$\beta = 0.30$、$\gamma = 0.20$（支援可配置以利敏感度分析）。
- **靜態優先權 $P_i \in [0, 1]$ 分層**：
  - 用電安全 / 過載保護：`1.00`
  - 換氣與健康：`0.85`
  - 溫濕度舒適（冷氣、除濕機）：`0.65`
  - 照明：`0.60`
  - 便利設備（熱水器等）：`0.35`
- **緊急度 $U_i(t) \in [0, 1]$**：
  $$U_i(t) = \min\left(1,\ \frac{|v_i(t) - \theta_i|}{\Delta_{i,\max}}\right)$$
  布林型感測器（如 PIR 有無人狀態）固定設為 $U_i(t) = 0.5$。
- **有界老化因子 $F_i(t) \in [0, 1]$**：
  $$F_i(t) = 1 - e^{-\kappa \cdot t_{\text{wait}, i}}$$
  預設 $\kappa = 0.1\ /\text{min}$（等待 10 分鐘 $F \approx 0.63$、30 分鐘 $F \approx 0.95$、60 分鐘 $F \approx 0.998$，上限嚴格鎖定於 `1.0`）。
- **安全覆寫加成 (Safety Override)**：若 $\text{crit}_i = \text{True}$，則：
  $$W_i(t) \leftarrow W_i(t) + M_{\text{safe}}$$
  預設 $M_{\text{safe}} = 5.0$，保證任何經老化飽和加權的便利規則皆無法覆蓋安全或過載保護規則。

### 3.3 狀態感知衝突圖建構 $G = (V, E)$

- **頂點集合 $V$**：
  1. 本時刻所有活躍候選動作節點 $k = (d_k, a_k)$。
  2. **維持現狀節點 (Device State Table)**：凡當前處於 `ON` 狀態且未被新觸發規則覆蓋之裝置，均納入系統功率總量計算，確保任意時刻 $\sum_{d \in \text{ON}} p_d \le P_{\max}$。
- **衝突邊集合 $E$**：
  1. **直接動作衝突 (Direct Conflict)**：同一裝置執行互斥動作，$d_u = d_v \land a_u \neq a_v$（如 `AC ON` 與 `AC OFF`）。
  2. **語意環境衝突 (Semantic Conflict)**：環境拮抗動作對（如 `AC ON` 與 `Window OPEN`、`Heater ON` 與 `AC ON`），加入無向邊 $(u, v) \in E$。

### 3.4 資源感知最佳化模型 (KCG-ILP)

令二元決策變數 $y_k \in \{0, 1\}$ 表示是否選中候選節點 $k$：

$$\max_{y} \sum_{k \in V} W_k(t) \cdot y_k - \epsilon \sum_{k \in V} p_k \cdot y_k - \lambda \sum_{k \in V} s_k \cdot y_k$$

受限於：
1. **供電上限約束**：$\sum_{k \in V} p_k \cdot y_k \le P_{\max}$
2. **衝突圖獨立集約束**：$y_u + y_v \le 1, \quad \forall (u, v) \in E$
3. **最小停留時間冷卻鎖定 (Cooldown Lock，可選)**：若裝置距離 `last_switch_ts` 未滿冷卻時間 $T_{\text{cool}}$，除遇 $\text{crit} = \text{True}$ 之安全規則外，鎖定維持原狀態以防止頻繁啟停震盪（Thrashing）。
4. **二元約束**：$y_k \in \{0, 1\}, \forall k \in V$。

預設關鍵參數：
- **省電平手懲罰係數 $\epsilon = 10^{-5}$**：同總權重下嚴格選出總功耗較低之組合。
- **狀態切換懲罰係數 $\lambda = 0.05$**：抑制感測數值於門檻附近雜訊震盪所造成之開關抖動。

**求解器與降級策略**：
- 主求解器為 **Google OR-Tools CBC**，並支援可選 `PuLP` (CBC) 後端。
- 於 $N \le 30$ 規模下平均決策延遲目標為 **< 10 ms**。
- 當 $N > 100$ 或超過求解時間上限時，自動切換至 `Greedy + Local Search` 啟發式備援求解器。

### 3.5 等待佇列與動態重評

- **入列條件**：僅將因**供電上限不足**（而非語意衝突）而落選之規則置入 `Waiting Queue`，記錄入列時間戳 `t_enter`。
- **重評觸發**：
  1. **事件驅動**：任一裝置轉為 `OFF` 釋放功率，或接收新感測事件時立即重評。
  2. **週期驅動**：預設每 `60 秒` 更新等待時間與 $F_i(t)$，並自動清除條件已不成立或逾時之過期規則。

---

## 4. 介面、設定與 Eclipse OM2M 整合規格

### 4.1 Sidecar REST API 規格

| 方法與路徑 | 用途 |
| :--- | :--- |
| `POST /api/v1/coordinate` | 路徑 A 嚴格協調契約（供 Java Semantic IPE 呼叫） |
| `POST /api/v1/reset` | 重置 Sidecar 持久化等待佇列（回傳 `{"status": "reset"}`） |
| `POST /api/v1/om2m/notify` | 路徑 B oneM2M `m2m:sgn` 接收端（支援 `vrq: true`、`sud: true`、`?dry_run=true`） |
| `GET /api/v1/om2m/status` | 回傳目前 `OM2MConfig`、即時連線探測（`?probe=true\|false`）、感測與派發紀錄 |
| `POST /api/v1/om2m/config` | 執行期動態更新 `OM2MConfig`（免重啟 Sidecar） |
| `POST /api/v1/om2m/sync_states` | 從目標 CSE 之 `Actuators/*/DATA/la` 同步真實裝置狀態 |
| `GET /api/v1/health` | Sidecar 存活檢查 |

**`POST /api/v1/coordinate` Request Schema**：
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

**`POST /api/v1/coordinate` Response Schema**：
```json
{
  "decision_latency_ms": 0.3,
  "total_allocated_power_w": 2300.0,
  "selected_rules": ["R1", "R2", "R4"],
  "rejected_by_conflict": [],
  "queued_by_resource": ["R3", "R5"],
  "dispatch_commands": [
    {"target_device": "AC", "action": "ON"},
    {"target_device": "Ventilation", "action": "ON"},
    {"target_device": "Lamp", "action": "ON"}
  ]
}
```

**`POST /api/v1/om2m/notify`（oneM2M `m2m:sgn`）處理規則**：
- `{"m2m:sgn": {"vrq": true, ...}}` → 立即回覆 `{"status": "verified", "vrq": true}` (`200 OK`) 完成訂閱驗證交握。
- `{"m2m:sgn": {"sud": true, ...}}` → 回覆 `{"status": "deleted", "sud": true}`。
- `{"m2m:sgn": {"sur": "...", "nev": {"rep": {"m2m:cin": {"con": ...}}}}}` → 相容 JSON 字串（如 `{"sensor":"Temperature","value":32.5}`）、純數字字串或物件型 `con`，更新感測快照後執行規則評估、`CoordinationEngine` 求解與去重 `m2m:cin` 回寫。

### 4.2 連線組態層 (`coordinator/om2m_config.py` / `.env.example`)

組態優先權（由高至低）：**執行期 `POST /api/v1/om2m/config` > 環境變數 `OM2M_*` > 專案根目錄 `.env` > 內建 Eclipse OM2M 預設值**。`.env` 解析與 HTTP 通訊皆僅使用 Python 標準庫。

| 環境變數 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `OM2M_IN_URL` | `http://localhost:8080` | IN-CSE Base URL |
| `OM2M_IN_CSE_ID` / `OM2M_IN_CSE_NAME` | `in-cse` / `in-name` | IN-CSE ID 與名稱 |
| `OM2M_MN_URL` | `http://localhost:8282` | MN-CSE Base URL |
| `OM2M_MN_CSE_ID` / `OM2M_MN_CSE_NAME` | `mn-cse` / `mn-name` | MN-CSE ID 與名稱 |
| `OM2M_ORIGIN` | `admin:admin` | 預設 `X-M2M-Origin`（另支援 `OM2M_IN_ORIGIN`、`OM2M_MN_ORIGIN` 分別覆寫） |
| `OM2M_SENSORS_AE` / `OM2M_ACTUATORS_AE` | `Sensors` / `Actuators` | 感測器與致動器 AE 名稱 |
| `OM2M_DATA_CNT` | `DATA` | 裝置資料子容器名稱 |
| `OM2M_ACTUATOR_TARGET_CSE` | `in` | 控制指令派發目標 CSE（`in` 或 `mn`） |
| `OM2M_NOTIFY_URL` | `http://localhost:8000/api/v1/om2m/notify` | 路徑 B 的 `SUB` 回呼位址 |
| `OM2M_POWER_BUDGET_W` | `3000` | 預設總供電上限（W） |
| `OM2M_TIMEOUT_SEC` | `1.5` | OM2M HTTP 請求逾時秒數 |

### 4.3 標準 oneM2M 資源樹與 CLI 工具

```text
MN-CSE (/~/mn-cse/mn-name)
└── Sensors (AE, ty=2)
    └── {Temperature | Humidity | Occupancy | Illuminance | CO2 | TotalPower | WaterTemperature}
        └── DATA (CNT, ty=3)
            └── [SubCoordinator (SUB, ty=23, 選用)]

IN-CSE (/~/in-cse/in-name)   # 或依 OM2M_ACTUATOR_TARGET_CSE=mn 改建於 MN-CSE
└── Actuators (AE, ty=2)
    └── {AC | Ventilation | Dehumidifier | Lamp | WaterHeater | Window | Heater}
        └── DATA (CNT, ty=3)
            └── 初始 CIN (ty=4, Window 為 CLOSE，其餘為 OFF)
```

必要 HTTP Headers：`X-M2M-Origin: <origin>`、`Content-Type: application/json;ty={2|3|4|23}`（AE=`2`、CNT=`3`、CIN=`4`、SUB=`23`）。

提供三個已註冊於 `pyproject.toml` 的標準 CLI：
- `uv run om2m-check [--json]`：只讀探測 `IN-CSE`、`MN-CSE`、`MN → IN` RemoteCSE 註冊狀態、`Sensors` 與 `Actuators` AE。
- `uv run om2m-init [--dry-run] [--target-cse {in,mn}] [--with-subscriptions] [--notify-url URL] [--json]`：冪等建立資源樹（`409 Conflict` 自動標記為 `EXISTS` 並安全跳過）。
- `uv run om2m-sim [--scenario {1,2,3,4}] [--temp ... --power ...] [--cse {mn,in}] [--dry-run]`：推送虛擬感測 `m2m:cin` 以驗證端對端流程。

### 4.4 純 JDK 8 Java 整合模組 (`om2m_integration/`)

1. **零第三方相依**：所有 `.java` 檔僅允許 `java.*` 標準庫 import，禁止放入第三方 JAR，確保相容於 Eclipse OM2M OSGi 環境並可通過 `javac -Xlint:all`。
2. **`CoordinatorClient.java`**：純 `HttpURLConnection` 用戶端與內建 JSON 解析器，對接 `POST /api/v1/coordinate`。
3. **`ActionDispatcher.java`**：支援預設 `IN-CSE` 與自訂 `cseId / cseName / actuatorsAe / dataContainer / origin` 建構子；對相同 `targetDevice` 進行去重，並抑制與現行狀態相同之 no-op 指令。
4. **`SemanticIpeBridge.java`**：提供 `fromSparqlRows()`（轉換 Apache Jena `QuerySolution` 資料列）、`fetchLatestDeviceStates()`（讀取 `/la` 最新狀態）與 `processAndDispatch()`（Sidecar 連線失敗時自動降級保留安全規則並排除同裝置衝突）。

---

## 5. 互動式 Web 視覺化介面與雙執行模式

1. **零外部網路依賴（Offline-First）**：所有前端函式庫（`Chart.js`、`Cytoscape.js`）與樣式均本機託管於 `dashboard/static/`；`dashboard/static/` 與 `docs/`（排除 `vendor/`）內**禁止**出現任何 `http://` 或 `https://` URL 字串。
2. **雙執行模式自動偵測**：
   - **`Sidecar Live`**：透過探測 `/api/v1/health` 啟用，呼叫真實 FastAPI + OR-Tools 後端；提供 `Mock OM2M` 切換開關及可收合之「OM2M 連線」設定抽屜（由 `GET /api/v1/om2m/status` 動態載入 URL，支援連線測試、執行期修改與 `/la` 狀態同步）。
   - **`GitHub Pages Static`**：於靜態託管環境自動啟用 `dashboard/static/static_engine.js`（純 JS Branch-and-Bound 精確 KCG-ILP 引擎），確保數值與 Python 核心完全一致；所有資源採用子路徑安全相對路徑，透過 `uv run build-pages` 同步輸出至 `docs/`。
3. **核心視覺化與互動功能**：
   - 支援 5 種協調模式切換（`FCFS`、`Static Priority`、`Greedy (W/p)`、`Static ILP`、`Proposed`）與 5 套即時互動劇本。
   - 動態溫度與供電上限 $P_{\max}$ 滑桿（即時呼叫求解器重算，禁止寫死結果）。
   - 即時 Cytoscape.js 衝突圖（區分直接衝突邊與語意衝突邊）、功率上限進度條、裝置 ON/OFF 狀態卡、5 方案並列比較條、防抖動冷卻時間軸、等待佇列老化進度條、Benchmark 實驗圖表分頁。
   - 內建 12 步流程控制器與雙視窗同步檢視頁（`/ui/presenter`，透過 `BroadcastChannel` 同步）。

---

## 6. 實驗評估基準與自動化驗收標準

### 6.1 五組 Baseline 消融對照

| Baseline | 衝突處理 | 資源限制 | 權重機制 | 驗證目標 |
| :--- | :---: | :---: | :---: | :--- |
| **1. `FCFS`** | 無 | 無 | 無 | 無協調基準：呈現衝突、過載與狀態震盪 |
| **2. `Static Priority + CG`** | 衝突圖 | 貪婪截斷 | 固定 $P$ | 驗證純優先權排序在資源受限下的次優解 |
| **3. `Greedy (W/p) + CG`** | 衝突圖 | 依 $W/p$ 裝入 | 固定 $P$ | 驗證啟發式貪婪與最佳化之效益差距 |
| **4. `Static-Weight ILP`** | 衝突圖 | KCG-ILP | 固定 $P$ | 消融基準：凸顯無動態老化時低權重規則飢餓現象 |
| **5. `Proposed Method`** | 衝突圖 | KCG-ILP + Tie-Break | 動態 $W(t)$ + 佇列 + 切換懲罰 | 驗證完整協調方案之衝突、省電、公平性與穩定度 |

### 6.2 測試情境

- **基準情境 A（直接語意衝突）**：`32°C`、濕度 `85%`、無人、用電超限，同時觸發 R1–R4（`AC`）及 R5（`Lamp`）。
- **基準情境 B（智慧教室 `3,000 W` 滿載）**：同時觸發 R1 冷氣 `1,500 W`、R2 換氣 `500 W`、R3 除濕機 `800 W`、R4 照明 `300 W`、R5 熱水器 `1,200 W`（總需求 `4,300 W`）。
- **基準情境 C（24 小時閉迴路模擬）**：步長 `1` 分鐘、共 `1,440` 時間步，模擬全天溫濕度、人流與用電波動。
- **基準情境 D（可擴展性壓力測試）**：隨機生成不同規模 $N$ 之規則與衝突邊，量測求解延遲曲線與 Fallback 行為。
- **互動邊界情境 3–5**：雙 `AC ON` 去重與跨裝置語意拮抗（`Window OPEN`、`Heater ON`）、等待 `60` 分鐘老化 vs 安全覆寫、門檻震盪冷卻鎖與突發過載破鎖。

### 6.3 六項評估指標與 24 小時基準結果

六項核心指標：`Conflict Rate (%)`、`Decision Latency (ms, mean & P95)`、`State Switching (次/小時)`、`Rule Satisfaction (%)`、`Resource Utilization (%) & Overload Count`、`Waiting Time (mean & max min)`。

以下為 `simulator/results/benchmark_metrics.csv` 之實測基準（1,440 步、`3,000 W` 上限）：

| Method | Conflict % | Mean Lat (ms) | P95 Lat (ms) | Sw/hr | Sat % | Util % | Overloads | Mean Wait (min) | Max Wait (min) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| FCFS | 1.19 | 0.04 | 0.06 | 19.42 | 100.0 | 108.8 | 323 | 0.00 | 0.00 |
| Static Priority + CG | 0.00 | 0.05 | 0.07 | 27.75 | 98.3 | 90.4 | 0 | 3.85 | 30.00 |
| Greedy (W/p) + CG | 0.00 | 0.05 | 0.08 | 19.92 | 99.2 | 68.9 | 0 | 6.19 | 30.00 |
| Static-Weight ILP | 0.00 | 0.33 | 0.79 | 19.33 | 99.0 | 89.3 | 0 | 5.42 | 30.00 |
| **Proposed Method** | **0.00** | **0.30** | **0.47** | **11.50** | **99.6** | **84.5** | **0** | **4.79** | **13.00** |

### 6.4 自動化驗收標準 (Acceptance Criteria)

| 驗收項目 | 預期結果 |
| :--- | :--- |
| **AC-1：情境 A 衝突消解** | `FCFS` 發出 5 筆 HTTP 且 `AC` 互斥閃爍；`Proposed` 選出 `{R2, R3, R5}`（權重 `15`）、衝突率 `0%`，去重後僅派發 `2` 筆指令（`AC OFF`、`Lamp ON`）。 |
| **AC-2：情境 B `3,000 W` 平手決策** | 選出 `{R1, R2, R4}`（權重 `24`、功耗 `2,300 W`），嚴格優於同權重 `24` 但耗電 `2,800 W` 之 `{R2, R3, R4, R5}`；`{R3, R5}` 進入佇列。 |
| **AC-3：情境 B `2,000 W` 動態調參** | 選出 `{R2, R3, R4}`（`1,600 W`、權重 `21`），`AC` 與 `WaterHeater` 進入佇列。 |
| **AC-4：老化、釋放與安全覆寫** | 時間推進使佇列 $F(t)$ 與 $W(t)$ 單調上升；`AC` 關閉釋放 `1,500 W` 後自動啟動 `{R3, R5}`（`2,800 W`）；等待 `60` 分鐘後仍絕不覆寫過載保護規則 `R_SAFE`。 |
| **AC-5：去重、冷卻防抖動與效能** | 雙重 `AC ON` 僅計 `1,500 W`；冷卻期有效降低無謂切換且允許安全破鎖；$N \le 30$ 平均延遲 `< 10 ms`；$N > 100$ 正確切換 Fallback 求解器。 |
| **AC-6：雙引擎一致與衛生規範** | `static_engine.js` 與 Python `coordinator/` 數值完全一致；`dashboard/static/` 與 `docs/` 零外部 URL；`om2m_integration/` 零第三方 JAR 且僅 `java.*` import。 |
| **AC-7：OM2M 整合與冪等初始化** | `om2m-check`、`om2m-init`（含 `409` 冪等與 `--dry-run`）、`om2m-sim`、`vrq: true` 交握、Webhook 去重派發、`sync_states` 與動態組態更新全數通過測試。 |
