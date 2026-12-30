# 既有 Eclipse OM2M（`MN-CSE` / `IN-CSE`）完整對接手冊

本專案在保留所有現有演示流程（5 套劇本、5 種演算法比較、12 步 PPT 簡報模式、`GitHub Pages Static` 離線展示）的前提下，提供完整的 **Eclipse OM2M 實機對接能力**。當你已經啟動既有的 `IN-CSE`（`:8080`）與 `MN-CSE`（`:8282`）時，可直接透過本手冊完成設定、初始化、端對端驗證與整合。

---

## 1. 整體架構與連接埠對照

本專案同時支援 **兩種對接路徑**，兩者皆共用同一套 `CoordinationEngine`（KCG-ILP 單一真相核心）：

```text
既有 Eclipse OM2M 環境                                    本專案 Coordination Sidecar (:8000)
┌───────────────────────────┐                            ┌─────────────────────────────────────┐
│ MN-CSE (:8282)            │  oneM2M RemoteCSE 註冊     │                                     │
│  └─ Sensors (AE)          ├──────────────┐             │  [路徑 A] POST /api/v1/coordinate   │
│      └─ <Sensor>/DATA     │              ▼             │   ▲  (既有 Java Semantic IPE 呼叫)   │
│          └─ SubCoordinator│  ┌──────────────────────┐  │   │                                 │
└───────────────────────────┘  │ IN-CSE (:8080)       │  │   ├─► CoordinationEngine (KCG-ILP)  │
                               │  ├─ mn-cse           │  │   │      ├─ Weight Engine           │
                               │  ├─ Actuators (AE)   │◄─┼───┤      ├─ Conflict Graph          │
                               │  │   └─ <Device>/DATA│  │   │      └─ OR-Tools Solver + Queue │
                               │  └─ (選用) Semantic  │  │   ▼                                 │
                               │      IPE 或 SUB 通知─┼──┼─► [路徑 B] POST /api/v1/om2m/notify │
                               └──────────────────────┘  │       (接收 m2m:sgn，免改 OSGi JAR) │
                                                         └─────────────────────────────────────┘
```

| 元件 | 預設位址 | 預設 CSE-ID / Name | 預設 Origin |
| :--- | :--- | :--- | :--- |
| **IN-CSE** | `http://localhost:8080` | `in-cse` / `in-name` | `admin:admin` |
| **MN-CSE** | `http://localhost:8282` | `mn-cse` / `mn-name` | `admin:admin` |
| **Coordinator Sidecar** | `http://localhost:8000` | — | — |

- **路徑 A（Java Semantic IPE 整合）**：適合已在 Eclipse OM2M 內執行 Apache Jena / SPARQL 規則引擎的情境，使用純 JDK 8 的 [om2m_integration/](om2m_integration/) 類別呼叫 `POST /api/v1/coordinate`。
- **路徑 B（oneM2M Subscription Webhook 整合）**：適合**不想重新打包 OM2M OSGi bundle** 的情境，只需在既有 `MN-CSE` 建立標準 `SUB` (`ty=23`)，由 Sidecar 接收 `m2m:sgn` 通知並自動回寫去重後的致動指令。

---

## 2. 標準 oneM2M 資源樹階層

初始化腳本 (`uv run om2m-init`) 會依 Eclipse OM2M 預設值建立以下資源樹（若資源已存在且回傳 `409 Conflict`，會自動視為已建立並安全跳過）：

```text
MN-CSE (/~/mn-cse/mn-name)
└── Sensors (AE, ty=2)
    ├── Temperature/DATA      [+ SubCoordinator (SUB, ty=23，選用)]
    ├── Humidity/DATA         [+ SubCoordinator]
    ├── Occupancy/DATA        [+ SubCoordinator]
    ├── Illuminance/DATA      [+ SubCoordinator]
    ├── CO2/DATA              [+ SubCoordinator]
    ├── TotalPower/DATA       [+ SubCoordinator]
    └── WaterTemperature/DATA [+ SubCoordinator]

IN-CSE (/~/in-cse/in-name)        ← 若設定 OM2M_ACTUATOR_TARGET_CSE=mn 則改建於 MN-CSE
└── Actuators (AE, ty=2)
    ├── AC/DATA               (初始 CIN: {"device":"AC","action":"OFF"})
    ├── Ventilation/DATA      (初始 CIN: {"device":"Ventilation","action":"OFF"})
    ├── Dehumidifier/DATA     (初始 CIN: {"device":"Dehumidifier","action":"OFF"})
    ├── Lamp/DATA             (初始 CIN: {"device":"Lamp","action":"OFF"})
    ├── WaterHeater/DATA      (初始 CIN: {"device":"WaterHeater","action":"OFF"})
    ├── Window/DATA           (初始 CIN: {"device":"Window","action":"CLOSE"})
    └── Heater/DATA           (初始 CIN: {"device":"Heater","action":"OFF"})
```

---

## 3. 環境設定（`.env` / 環境變數 / 執行期 API）

若使用 Eclipse OM2M 預設值（`:8080`、`:8282`、`in-cse/in-name`、`mn-cse/mn-name`、`admin:admin`），**完全不需額外建立設定檔**即可直接使用。

如需覆寫位址、帳號或資源名稱，請複製 [.env.example](.env.example) 為 `.env`：

```bash
cp .env.example .env
```

常用設定項（優先順序：**執行期 `POST /api/v1/om2m/config` > 環境變數 > `.env` > 內建預設值**）：

| 變數名稱 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `OM2M_IN_URL` | `http://localhost:8080` | IN-CSE Base URL |
| `OM2M_IN_CSE_ID` / `OM2M_IN_CSE_NAME` | `in-cse` / `in-name` | IN-CSE 識別碼與名稱 |
| `OM2M_MN_URL` | `http://localhost:8282` | MN-CSE Base URL |
| `OM2M_MN_CSE_ID` / `OM2M_MN_CSE_NAME` | `mn-cse` / `mn-name` | MN-CSE 識別碼與名稱 |
| `OM2M_ORIGIN` | `admin:admin` | 預設 `X-M2M-Origin`（可另用 `OM2M_IN_ORIGIN`、`OM2M_MN_ORIGIN` 分別覆寫） |
| `OM2M_SENSORS_AE` | `Sensors` | 感測器 AE 名稱 |
| `OM2M_ACTUATORS_AE` | `Actuators` | 致動器 AE 名稱 |
| `OM2M_DATA_CNT` | `DATA` | 裝置資料子容器名稱 |
| `OM2M_ACTUATOR_TARGET_CSE` | `in` | 控制指令派發目標（`in` 或 `mn`） |
| `OM2M_NOTIFY_URL` | `http://localhost:8000/api/v1/om2m/notify` | 路徑 B 的 `SUB` 回呼 URL |
| `OM2M_POWER_BUDGET_W` | `3000` | 預設供電上限（W） |
| `OM2M_TIMEOUT_SEC` | `1.5` | 對 OM2M HTTP 請求逾時秒數 |

> **跨主機／Docker 注意事項**：若 Eclipse OM2M 執行在 Docker 容器或其他機器，請將 `OM2M_NOTIFY_URL` 改為 OM2M 可連回 Sidecar 的實際 IP／主機名稱（例如 `http://host.docker.internal:8000/api/v1/om2m/notify`），否則註冊 `SUB` 時 oneM2M 的 `vrq` 驗證會失敗。

---

## 4. 初始化與診斷標準流程

請依下列步驟確認並初始化既有 `MN-CSE` 與 `IN-CSE`：

### 步驟 1：只讀連線診斷（確認 IN / MN 與註冊狀態）
```bash
uv run om2m-check
# 需要機器可讀格式可加上 --json
```
檢查項目：`IN-CSE Root`、`MN-CSE Root`、`MN -> IN Registration`、`Sensors AE (MN)`、`Actuators AE (IN/MN)`。

### 步驟 2：預覽即將建立的資源（Dry-Run，不寫入）
```bash
uv run om2m-init --dry-run
# 若採路徑 B（Webhook），加上 --with-subscriptions 一併預覽 SUB
uv run om2m-init --dry-run --with-subscriptions
```

### 步驟 3：執行冪等初始化
- **僅建立 `Sensors` / `Actuators` / 初始狀態 `CIN`（適合路徑 A）**：
  ```bash
  uv run om2m-init
  ```
- **一併註冊 `SUB` 訂閱通知（適合路徑 B，請先啟動 Sidecar `uv run start`）**：
  ```bash
  # 終端機 1
  uv run start

  # 終端機 2
  uv run om2m-init --with-subscriptions
  ```
  > 若要將 `Actuators` 改建在 `MN-CSE`，可加上 `--target-cse mn`。

### 步驟 4：再次檢查並注入虛擬感測資料做端對端驗證
```bash
uv run om2m-check
uv run om2m-sim --scenario 1
# 或自訂數值
uv run om2m-sim --temp 33 --humidity 85 --power 3200
```
接著可在 Dashboard（`http://127.0.0.1:8000/ui`）右上角點擊 **「OM2M 連線」**，查看狀態燈號、動態修改連線位址或同步 CSE 裝置狀態；並取消勾選 **`Mock OM2M`** 切換為實機派發。

---

## 5. 雙路徑整合方式

### 路徑 A：Java Semantic IPE 整合（無第三方 JAR、純 JDK 8）

[om2m_integration/](om2m_integration/) 內的所有 `.java` 檔皆嚴格限制僅使用 `java.*` 標準庫，可直接編譯或放進 Eclipse OM2M OSGi bundle：

```bash
javac -Xlint:all om2m_integration/*.java
java -cp om2m_integration Om2mIntegrationSelfTest          # 離線單元驗證
java -cp om2m_integration Om2mIntegrationSelfTest --live   # 搭配 :8000 Sidecar 實測
```

在既有 Semantic IPE 取得 Apache Jena `QuerySolution` 結果後，直接透過 [SemanticIpeBridge.java](om2m_integration/SemanticIpeBridge.java) 呼叫協調器與回寫 OM2M：

```java
// 1. 建立 Client / Dispatcher / Bridge（預設對應 IN-CSE:8080, in-cse/in-name, admin:admin）
CoordinatorClient client = new CoordinatorClient("http://localhost:8000/api/v1/coordinate", 500, 1000);
ActionDispatcher dispatcher = new ActionDispatcher(
    "http://localhost:8080", "in-cse", "in-name", "Actuators", "DATA", "admin:admin");
SemanticIpeBridge bridge = new SemanticIpeBridge(
    client, dispatcher,
    "http://localhost:8080", "in-cse", "in-name", "Actuators", "DATA", "admin:admin");

// 2. 將 SPARQL 結果列轉為 TriggeredRule（鍵名：ruleId, targetDevice, action, basePriority, ...）
List<CoordinatorClient.TriggeredRule> rules = SemanticIpeBridge.fromSparqlRows(sparqlRows);

// 3. 從 /la 讀取最新裝置狀態並執行協調＋去重派發（Sidecar 逾時會自動降級保留安全規則）
Map<String, CoordinatorClient.DeviceState> states = bridge.fetchLatestDeviceStates(ratedPowers);
CoordinatorClient.CoordinationResponse res = bridge.processAndDispatch(
    rules, states, 3000.0, System.currentTimeMillis() / 1000L);
```

### 路徑 B：oneM2M Subscription Webhook（免改動 OM2M OSGi JAR）

只要透過 `uv run om2m-init --with-subscriptions` 建立 `SUB`，當 `MN-CSE` 收到感測 `m2m:cin` 時，會自動發送 `m2m:sgn` 至 Sidecar 的 `POST /api/v1/om2m/notify`：
1. Sidecar 收到 `{"m2m:sgn": {"vrq": true}}` 時自動回覆 `200 OK` 完成訂閱驗證。
2. 收到感測更新時解析感測器名稱與數值（相容 JSON 或純數字型 `con`），評估對應語意規則並送入 `CoordinationEngine`（KCG-ILP）。
3. 經過**去重與狀態差異抑制 (no-op suppression)** 後，僅針對狀態真正改變的裝置發送 `POST` `m2m:cin` (`ty=4`) 至 `Actuators/<device>/DATA`。

---

## 6. 接口與 HTTP Headers 規格總覽

### Sidecar API 端點（`:8000`）

| 方法與路徑 | 用途 |
| :--- | :--- |
| `POST /api/v1/coordinate` | 路徑 A 嚴格協調契約（回傳 `decision_latency_ms`、`total_allocated_power_w`、`selected_rules`、`rejected_by_conflict`、`queued_by_resource`、`dispatch_commands`） |
| `POST /api/v1/reset` | 重置 Sidecar 持久化等待佇列 |
| `POST /api/v1/om2m/notify` | 路徑 B oneM2M `m2m:sgn` 接收端（支援 `?dry_run=true` 乾跑驗證） |
| `GET /api/v1/om2m/status` | 查詢目前設定、即時探測結果（`?probe=true\|false`）、最新感測與派發紀錄 |
| `POST /api/v1/om2m/config` | 執行期動態更新連線設定（免重啟） |
| `POST /api/v1/om2m/sync_states` | 從目標 CSE 的 `Actuators/*/DATA/la` 同步實際裝置狀態 |
| `GET /api/v1/health` | Sidecar 存活檢查 |

### oneM2M 必要 HTTP Headers

| 資源類型 | `Content-Type` | 必要 Header |
| :--- | :--- | :--- |
| Application Entity (`AE`) | `application/json;ty=2` | `X-M2M-Origin: admin:admin` |
| Container (`CNT`) | `application/json;ty=3` | `X-M2M-Origin: admin:admin` |
| ContentInstance (`CIN`) | `application/json;ty=4` | `X-M2M-Origin: admin:admin` |
| Subscription (`SUB`) | `application/json;ty=23` | `X-M2M-Origin: admin:admin` |

### `POST /api/v1/om2m/notify` 範例負載

訂閱驗證交握 (`vrq`)：
```json
{
  "m2m:sgn": {
    "vrq": true,
    "sur": "/mn-cse/mn-name/Sensors/Temperature/DATA/SubCoordinator"
  }
}
```

感測數值更新通知 (`nev.rep.m2m:cin`)：
```json
{
  "m2m:sgn": {
    "sur": "/mn-cse/mn-name/Sensors/Temperature/DATA/SubCoordinator",
    "nev": {
      "rep": {
        "m2m:cin": {
          "con": "{\"sensor\":\"Temperature\",\"value\":32.5}"
        }
      }
    }
  }
}
```

快速測試指令（不寫入 CSE）：
```bash
curl -X POST "http://127.0.0.1:8000/api/v1/om2m/notify?dry_run=true" \
  -H "Content-Type: application/json" \
  -d '{"m2m:sgn":{"sur":"/mn-cse/mn-name/Sensors/Temperature/DATA/SubCoordinator","nev":{"rep":{"m2m:cin":{"con":"33.0"}}}}}'
```

---

## 7. 常見排錯指南

| 現象 / 狀態碼 | 可能原因 | 處理方式 |
| :--- | :--- | :--- |
| **`401 / 403 Forbidden`** | `X-M2M-Origin` 與既有 CSE ACP 權限不符 | 確認 `.env` 的 `OM2M_ORIGIN`（或 `OM2M_IN_ORIGIN` / `OM2M_MN_ORIGIN`）設定正確 |
| **`404 Not Found`** | `CSE-ID`/`CSE-Name` 或資源路徑不存在、MN 尚未註冊至 IN | 執行 `uv run om2m-check` 確認；若欠缺 AE/CNT 請執行 `uv run om2m-init` |
| **`409 Conflict`** | 資源已存在 | 正常現象，`uv run om2m-init` 會自動標示為 `EXISTS` 並跳過 |
| **`SUB` 註冊失敗 / `vrq` 逾時** | Sidecar 未啟動，或 `OM2M_NOTIFY_URL` 對 OM2M 不可達 | 先執行 `uv run start`；若跨主機/Docker 請將 `OM2M_NOTIFY_URL` 改為可連回 IP |
| **Dashboard 顯示 `Fallback Mock`** | 取消勾選 `Mock OM2M` 後，目標 CSE 暫時無法連線 | 系統自動降級保留演示可用性；點擊右上角「OM2M 連線」→「測試連線」確認狀態 |
