# 從零開始設定、初始化與擴充 Eclipse OM2M 使用指南

本指南說明如何從一個**完全乾淨、未做任何修改、無任何裝置與訂閱**的 Eclipse OM2M 環境（`IN-CSE` + `MN-CSE`）出發，完成設定、初始化、端對端實測，以及如何加入**自訂感測器、自訂致動設備、自訂語意規則與跨裝置語意衝突**。

> 若想了解核心演算法數學模型與 REST 契約細節，請參閱 [spec.md](spec.md)；工程約束與測試規範請參閱 [agent.md](agent.md)。

---

## 第 1 章｜環境需求與前置檢查

### 1.1 必要軟體
| 軟體 | 建議版本 | 用途 |
| :--- | :--- | :--- |
| **Eclipse OM2M** | 1.x（乾淨的 `in-cse` 與 `mn-cse` 執行目錄） | 提供標準 oneM2M `IN-CSE` 與 `MN-CSE` |
| **Java (JDK)** | **JDK 1.8 (Java 8)** | 啟動 Eclipse OM2M 與編譯 [om2m_integration/](om2m_integration/) |
| **Python** | **3.12**（已由 `.python-version` 指定） | 執行協調 Sidecar、初始化與模擬工具 |
| **uv** | 最新穩定版 | 管理 Python 虛擬環境與 CLI 指令（建議；無 `uv` 環境可直接用 Python `venv` + `pip`） |

若本機安裝多個 JDK 版本，請先確認啟動 OM2M 與編譯 `om2m_integration/` 的終端機使用 Java 8：

```bash
java -version
javac -version
# macOS 範例（切換至 Java 8）
export JAVA_HOME=$(/usr/libexec/java_home -v 1.8)
```

### 1.2 安裝本專案相依套件
於專案根目錄執行：

```bash
uv sync
# 無 uv 環境：
# python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
# (Windows 啟用虛擬環境：.venv\Scripts\activate)
```

### 1.3 確認預設連接埠未被佔用
本專案預設使用以下 3 個本機連接埠：

| 服務 | 預設連接埠 | 預設位址 |
| :--- | :--- | :--- |
| Eclipse OM2M `IN-CSE` | `8080` | `http://localhost:8080` |
| Eclipse OM2M `MN-CSE` | `8282` | `http://localhost:8282` |
| Coordination Sidecar & Dashboard | `8000` | `http://127.0.0.1:8000` |

檢查指令（macOS / Linux）：

```bash
lsof -i :8080 -i :8282 -i :8000
```

---

## 第 2 章｜啟動乾淨的 Eclipse OM2M（`IN-CSE` → `MN-CSE`）

### 2.1 確認預設組態（無需修改）
乾淨的 Eclipse OM2M 內建 `configuration/config.ini` 預設值即與本專案完全相容，**不需手動修改**：

- `IN-CSE`：`org.eclipse.om2m.cseBaseId=in-cse`、`cseBaseName=in-name`、HTTP Port `8080`、帳號 `admin:admin`
- `MN-CSE`：`org.eclipse.om2m.cseBaseId=mn-cse`、`cseBaseName=mn-name`、HTTP Port `8282`、帳號 `admin:admin`、`remoteCseAddress=127.0.0.1`、`remoteCsePort=8080`

### 2.2 依正確順序啟動兩個節點
> **重要**：請務必**先啟動 `IN-CSE`，再啟動 `MN-CSE`**，讓 `MN-CSE` 啟動時能自動完成對 `IN-CSE` 的 `RemoteCSE` 註冊。

**終端機 1 — 啟動 `IN-CSE`（`:8080`）**
```bash
cd <你的 Eclipse OM2M in-cse 目錄>
./start.sh        # Windows 請執行 start.bat
```
等待 console 停止滾動並出現 `osgi>` 提示字元。

**終端機 2 — 啟動 `MN-CSE`（`:8282`）**
```bash
cd <你的 Eclipse OM2M mn-cse 目錄>
./start.sh        # Windows 請執行 start.bat
```
同樣等待出現 `osgi>`，表示 `MN-CSE` 已就緒並嘗試向 `IN-CSE` 註冊。

### 2.3 驗證乾淨初始狀態
1. **瀏覽器檢查**：開啟 `http://localhost:8080/webpage`，使用 `admin` / `admin` 登入，展開 `in-name` 節點：
   - 應可看到 **`mn-cse`**（遠端 CSE 節點，代表 `MN → IN` 註冊成功）。
   - 此時**尚未**有任何 `Sensors`、`Actuators` AE 或 `SUB` 訂閱。
2. **使用本專案診斷工具檢查**：

```bash
cd <本專案根目錄>
uv run om2m-check
# 無 uv 環境：
# python -m scripts.om2m_bootstrap check
```

乾淨狀態下的**預期輸出**如下（`Overall: NOT READY` 屬正常現象，因為尚未初始化資源樹）：

```text
=== Eclipse OM2M Connectivity Check ===
  [OK  ] IN-CSE Root              http://localhost:8080/~/in-cse/in-name  (HTTP 200)
  [OK  ] MN-CSE Root              http://localhost:8282/~/mn-cse/mn-name  (HTTP 200)
  [OK  ] MN -> IN Registration    http://localhost:8080/~/in-cse/in-name/mn-cse  (HTTP 200)
  [MISS] Sensors AE (MN)          http://localhost:8282/~/mn-cse/mn-name/Sensors  (HTTP 404)
  [MISS] Actuators AE (IN)        http://localhost:8080/~/in-cse/in-name/Actuators  (HTTP 404)
Overall: NOT READY
```

> 若 `MN -> IN Registration` 顯示 `[MISS]`，請先確認 `IN-CSE` 先於 `MN-CSE` 啟動，或參閱第 8 章排錯指南。

---

## 第 3 章｜連線組態設定（選用）

如果使用上述 Eclipse OM2M 預設值，**可跳過本章，不需建立任何設定檔**。

若你的環境有自訂 Port、IP、Origin、資源命名，或希望將致動器建立於 `MN-CSE`，請複製 [.env.example](.env.example) 為 `.env`：

```bash
cp .env.example .env
```

組態載入優先權（由高至低）：**執行期 `POST /api/v1/om2m/config` ＞ 環境變數 `OM2M_*` ＞ `.env` ＞ 內建 Eclipse OM2M 預設值**。

| 環境變數 | 預設值 | 說明 |
| :--- | :--- | :--- |
| `OM2M_IN_URL` | `http://localhost:8080` | `IN-CSE` Base URL |
| `OM2M_IN_CSE_ID` / `OM2M_IN_CSE_NAME` | `in-cse` / `in-name` | `IN-CSE` ID 與名稱 |
| `OM2M_MN_URL` | `http://localhost:8282` | `MN-CSE` Base URL |
| `OM2M_MN_CSE_ID` / `OM2M_MN_CSE_NAME` | `mn-cse` / `mn-name` | `MN-CSE` ID 與名稱 |
| `OM2M_ORIGIN` | `admin:admin` | 預設 `X-M2M-Origin`（可另用 `OM2M_IN_ORIGIN`、`OM2M_MN_ORIGIN` 分別覆寫） |
| `OM2M_SENSORS_AE` | `Sensors` | 感測器 AE 名稱 |
| `OM2M_ACTUATORS_AE` | `Actuators` | 致動器 AE 名稱 |
| `OM2M_DATA_CNT` | `DATA` | 裝置資料子容器名稱 |
| `OM2M_ACTUATOR_TARGET_CSE` | `in` | 控制指令派發目標 CSE（`in` 或 `mn`） |
| `OM2M_NOTIFY_URL` | `http://localhost:8000/api/v1/om2m/notify` | 訂閱通知 (`SUB`) 回呼 URL |
| `OM2M_POWER_BUDGET_W` | `3000` | 系統預設總供電上限（W） |
| `OM2M_TIMEOUT_SEC` | `1.5` | 對 OM2M HTTP 請求逾時秒數 |

> **跨主機／Docker 注意**：若 Eclipse OM2M 與 Sidecar 不在同一台主機或位於容器內，請勿將 `OM2M_NOTIFY_URL` 保留為 `localhost`，必須改為 OM2M 實際能連回 Sidecar 的位址（例如 `http://host.docker.internal:8000/api/v1/om2m/notify` 或區網 IP）。

---

## 第 4 章｜啟動 Coordination Sidecar（建立訂閱前必做）

在註冊 oneM2M 訂閱（`SUB`, `ty=23`）時，Eclipse OM2M 會**立刻**向 `nu` 指定的位址發送驗證交握請求 `{"m2m:sgn": {"vrq": true}}`。因此**建立訂閱前必須先啟動 Sidecar**，讓 `POST /api/v1/om2m/notify` 正確回覆 `200 OK`。

**終端機 3 — 啟動 Sidecar 與 Web Dashboard**
```bash
uv run start
# 無 uv 環境：
# python main.py
```

啟動後可於另一個終端機確認健康狀態：

```bash
curl http://127.0.0.1:8000/api/v1/health
# 預期回傳：{"status":"ok","service":"semantic-rule-coordinator"}
```

---

## 第 5 章｜一鍵冪等初始化資源樹與訂閱

### 5.1 初始化後建立的標準資源樹

```text
MN-CSE (/~/mn-cse/mn-name)
└── Sensors (AE, ty=2)
    ├── Temperature/DATA      [+ SubCoordinator (SUB, ty=23)]
    ├── Humidity/DATA         [+ SubCoordinator (SUB, ty=23)]
    ├── Occupancy/DATA        [+ SubCoordinator (SUB, ty=23)]
    ├── Illuminance/DATA      [+ SubCoordinator (SUB, ty=23)]
    ├── CO2/DATA              [+ SubCoordinator (SUB, ty=23)]
    ├── TotalPower/DATA       [+ SubCoordinator (SUB, ty=23)]
    └── WaterTemperature/DATA [+ SubCoordinator (SUB, ty=23)]

IN-CSE (/~/in-cse/in-name)        ← 若指定 --target-cse mn 則改建於 MN-CSE
└── Actuators (AE, ty=2)
    ├── AC/DATA               (初始 CIN: {"device":"AC","action":"OFF"})
    ├── Ventilation/DATA      (初始 CIN: {"device":"Ventilation","action":"OFF"})
    ├── Dehumidifier/DATA     (初始 CIN: {"device":"Dehumidifier","action":"OFF"})
    ├── Lamp/DATA             (初始 CIN: {"device":"Lamp","action":"OFF"})
    ├── WaterHeater/DATA      (初始 CIN: {"device":"WaterHeater","action":"OFF"})
    ├── Window/DATA           (初始 CIN: {"device":"Window","action":"CLOSE"})
    └── Heater/DATA           (初始 CIN: {"device":"Heater","action":"OFF"})
```

### 5.2 執行初始化步驟

**步驟 1：乾跑預覽（不對 OM2M 寫入任何資料）**
```bash
uv run om2m-init --dry-run --with-subscriptions
# 無 uv 環境：
# python -m scripts.om2m_bootstrap --dry-run --with-subscriptions
```

**步驟 2：正式執行初始化（推薦：Webhook 閉迴路免改 OM2M OSGi）**
```bash
uv run om2m-init --with-subscriptions
# 無 uv 環境：
# python -m scripts.om2m_bootstrap --with-subscriptions
```
- 每個尚未建立的資源會顯示 `[CREATED]`；若資源已存在（HTTP `409 Conflict`），會自動標記為 `[EXISTS]` 並安全跳過，可重複執行（完全冪等）。
- 若你採用 **方式 C（自訂 Java Semantic IPE）** 不需要訂閱通知，可改執行 `uv run om2m-init`（不加 `--with-subscriptions`）。
- 若要將 `Actuators` 改建在 `MN-CSE`，可加上 `--target-cse mn`。

**步驟 3：再次診斷確認全部就緒**
```bash
uv run om2m-check
# 無 uv 環境：
# python -m scripts.om2m_bootstrap check
```
預期輸出：

```text
=== Eclipse OM2M Connectivity Check ===
  [OK  ] IN-CSE Root              http://localhost:8080/~/in-cse/in-name  (HTTP 200)
  [OK  ] MN-CSE Root              http://localhost:8282/~/mn-cse/mn-name  (HTTP 200)
  [OK  ] MN -> IN Registration    http://localhost:8080/~/in-cse/in-name/mn-cse  (HTTP 200)
  [OK  ] Sensors AE (MN)          http://localhost:8282/~/mn-cse/mn-name/Sensors  (HTTP 200)
  [OK  ] Actuators AE (IN)        http://localhost:8080/~/in-cse/in-name/Actuators  (HTTP 200)
Overall: READY
```

**步驟 4：至 Eclipse OM2M Web UI 確認**
- `http://localhost:8080/webpage`：展開 `in-name` → `Actuators` → 7 台裝置與初始 `DATA` `cin`。
- `http://localhost:8282/webpage`：展開 `mn-name` → `Sensors` → 7 種感測器、`DATA` 與 `SubCoordinator`。

---

## 第 6 章｜三種實際使用方式（端對端操作）

### 方式 A：真實閉迴路測試（Path B — Webhook 自動協調）

1. **同步初始致動器狀態到 Sidecar**
   ```bash
   curl -X POST http://127.0.0.1:8000/api/v1/om2m/sync_states
   ```
2. **向 `MN-CSE` 注入感測事件**（觸發 `SUB` → Sidecar KCG-ILP → 回寫 `IN-CSE`）
   ```bash
   # 內建劇本預設值
   uv run om2m-sim --scenario 1
   # 無 uv 環境：
   # python -m scripts.om2m_sensor_sim --scenario 1

   # 或自訂感測數值
   uv run om2m-sim --temp 33 --humidity 85 --power 3200
   # 無 uv 環境：
   # python -m scripts.om2m_sensor_sim --temp 33 --humidity 85 --power 3200
   ```
3. **驗證 Sidecar 狀態與 `IN-CSE` 最新控制指令**
   ```bash
   # 查看最新感測值、觸發規則與派發紀錄
   curl "http://127.0.0.1:8000/api/v1/om2m/status?probe=false"

   # 直接讀取 IN-CSE 上 AC 最新的 m2m:cin
   curl -H "X-M2M-Origin: admin:admin" -H "Accept: application/json" \
     http://localhost:8080/~/in-cse/in-name/Actuators/AC/DATA/la
   ```
   重複送出相同條件時，Sidecar 會自動進行**去重與狀態差異抑制 (no-op suppression)**，不會發出多餘的 HTTP 控制請求。

4. **自行接入實體感測器或外部程式**（對 `MN-CSE` 寫入 `ty=4` `m2m:cin`）：
   - `con` 欄位同時支援 **JSON 字串**與**純數字字串**兩種格式：
   ```bash
   # 格式 1：JSON 字串
   curl -X POST http://localhost:8282/~/mn-cse/mn-name/Sensors/Temperature/DATA \
     -H "X-M2M-Origin: admin:admin" \
     -H "Content-Type: application/json;ty=4" \
     -d '{"m2m:cin":{"cnf":"text/plain:0","con":"{\"sensor\":\"Temperature\",\"value\":32.5}"}}'

   # 格式 2：純數字字串（自動由訂閱路徑 sur 判斷感測器名稱）
   curl -X POST http://localhost:8282/~/mn-cse/mn-name/Sensors/Temperature/DATA \
     -H "X-M2M-Origin: admin:admin" \
     -H "Content-Type: application/json;ty=4" \
     -d '{"m2m:cin":{"cnf":"text/plain:0","con":"32.5"}}'
   ```

### 方式 B：透過 Web Dashboard 實機派發與監控

1. 瀏覽器開啟 `http://127.0.0.1:8000/ui/`（右上角應顯示綠色 **`Sidecar Live`**）。
2. 點擊右上角 **「OM2M 連線」** 開啟連線抽屜，確認 `IN-CSE`、`MN-CSE`、`MN → IN 註冊` 皆為綠燈；可點擊 **「從 CSE 同步裝置狀態」** 讀取即時狀態。
3. **取消勾選 `Mock OM2M`**，切換為真實 OM2M 派發模式。
4. 點選任一劇本或拖曳溫度／供電上限滑桿，觀察下方 **OM2M HTTP 指令去重統計** 顯示 `201 OK (Live OM2M)`，同時於 `http://localhost:8080/webpage` 重新整理確認對應 `Actuators/<裝置>/DATA` 出現新的 `cin`。

### 方式 C（進階）：整合自訂 Java Semantic IPE（Path A）

如果你在 Eclipse OM2M 內建或自行維護 Apache Jena / SPARQL OSGi Bundle，可直接使用純 JDK 8（零第三方 JAR、僅 `java.*` import）的 [om2m_integration/](om2m_integration/) 模組：

```bash
# 編譯與驗證（需先啟動 Sidecar :8000）
javac -Xlint:all om2m_integration/*.java
java -cp om2m_integration Om2mIntegrationSelfTest --live
```

於你的 Semantic IPE 中呼叫 [SemanticIpeBridge.java](om2m_integration/SemanticIpeBridge.java)：

```java
CoordinatorClient client = new CoordinatorClient(
    "http://localhost:8000/api/v1/coordinate", 500, 1000);
ActionDispatcher dispatcher = new ActionDispatcher(
    "http://localhost:8080", "in-cse", "in-name", "Actuators", "DATA", "admin:admin");
SemanticIpeBridge bridge = new SemanticIpeBridge(
    client, dispatcher,
    "http://localhost:8080", "in-cse", "in-name", "Actuators", "DATA", "admin:admin");

// 將 Apache Jena QuerySolution 轉為 List<Map<String, String>>
List<CoordinatorClient.TriggeredRule> rules = SemanticIpeBridge.fromSparqlRows(sparqlRows);

// 從 /la 讀取最新狀態、呼叫 POST /api/v1/coordinate 並去重回寫（Sidecar 斷線時自動保留安全規則）
Map<String, CoordinatorClient.DeviceState> states = bridge.fetchLatestDeviceStates(ratedPowers);
CoordinatorClient.CoordinationResponse res = bridge.processAndDispatch(
    rules, states, 3000.0, System.currentTimeMillis() / 1000L);
```

---

## 第 7 章｜擴充指南：如何加入自訂感測器、設備與規則

本章以一個完整範例說明擴充流程：**新增 `PM25` 感測器 + `AirPurifier`（空氣清淨機，`250 W`）致動器 + `R_PURIFIER` 規則（`PM25 > 35` → 開啟清淨機）+ 跨裝置語意衝突（`AirPurifier ON` 與 `Window OPEN` 互斥）**。

### 7.1 加入自訂感測器（範例：`PM25`）

1. **註冊感測器名稱**：開啟 [coordinator/om2m_bridge.py](coordinator/om2m_bridge.py)，在 `DEFAULT_SENSORS` 加入 `"PM25"`：
   ```python
   DEFAULT_SENSORS: tuple[str, ...] = (
       "Temperature",
       "Humidity",
       "Occupancy",
       "Illuminance",
       "CO2",
       "TotalPower",
       "WaterTemperature",
       "PM25",  # 新增
   )
   ```
   `_SENSOR_LOOKUP` 會自動建立大小寫不敏感的對應表，供 `sur` 路徑與 `con["sensor"]` 辨識。

2. **在 OM2M 建立容器與訂閱**（二選一）：
   - **自動冪等建立（推薦）**：直接重跑 `uv run om2m-init --with-subscriptions`（既有的資源會顯示 `[EXISTS]` 不受影響，只會新建 `Sensors/PM25`、`DATA` 與 `SubCoordinator`）。
   - **手動 `curl` 建立**（不透過初始化腳本時使用）：
     ```bash
     # 1) 建立 PM25 容器 (ty=3)
     curl -X POST http://localhost:8282/~/mn-cse/mn-name/Sensors \
       -H "X-M2M-Origin: admin:admin" -H "Content-Type: application/json;ty=3" \
       -d '{"m2m:cnt":{"rn":"PM25"}}'

     # 2) 建立 DATA 子容器 (ty=3)
     curl -X POST http://localhost:8282/~/mn-cse/mn-name/Sensors/PM25 \
       -H "X-M2M-Origin: admin:admin" -H "Content-Type: application/json;ty=3" \
       -d '{"m2m:cnt":{"rn":"DATA"}}'

     # 3) 建立 SUB 訂閱 (ty=23，需先啟動 Sidecar)
     curl -X POST http://localhost:8282/~/mn-cse/mn-name/Sensors/PM25/DATA \
       -H "X-M2M-Origin: admin:admin" -H "Content-Type: application/json;ty=23" \
       -d '{"m2m:sub":{"rn":"SubCoordinator","nu":["http://localhost:8000/api/v1/om2m/notify"],"nct":2,"enc":{"net":[3]}}}'
     ```

3. **測試推送感測資料**：直接以 `curl` 推送 `m2m:cin`（若要使用 `uv run om2m-sim --pm25 60`，可在 [scripts/om2m_sensor_sim.py](scripts/om2m_sensor_sim.py) 的 `sim_cli()` 新增對應參數）。

### 7.2 加入自訂致動設備（範例：`AirPurifier`，`250 W`）

1. **設定額定功耗（W）**：開啟 [coordinator/models.py](coordinator/models.py)，在 `DEFAULT_DEVICE_POWERS` 加入裝置與功率：
   ```python
   DEFAULT_DEVICE_POWERS: dict[str, float] = {
       "AC": 1500.0,
       "Ventilation": 500.0,
       "Dehumidifier": 800.0,
       "Lamp": 300.0,
       "WaterHeater": 1200.0,
       "Heater": 1500.0,
       "Projector": 400.0,
       "Window": 0.0,
       "AirPurifier": 250.0,  # 新增
   }
   ```
   > 系統解析功耗的優先順序（`resolve_device_power()`）：即時 `device_states[device].power_w`（＞ 0）＞ 規則中的 `rule.power_w` ＞ `DEFAULT_DEVICE_POWERS`。

2. **設定初始狀態**：開啟 [coordinator/om2m_bridge.py](coordinator/om2m_bridge.py)，在 `DEFAULT_ACTUATORS` 加入初始狀態：
   ```python
   DEFAULT_ACTUATORS: dict[str, str] = {
       "AC": "OFF",
       "Ventilation": "OFF",
       "Dehumidifier": "OFF",
       "Lamp": "OFF",
       "WaterHeater": "OFF",
       "Window": "CLOSE",
       "Heater": "OFF",
       "AirPurifier": "OFF",  # 新增
   }
   ```
   > 若未來需要 `ON`/`OFF`/`OPEN`/`CLOSE` 以外的新動作字串，請一併更新 `om2m_bridge.py` 的 `_VALID_ACTIONS`，並視該動作是否耗電調整 [coordinator/conflict_graph.py](coordinator/conflict_graph.py) 中的 `is_power_consuming_action()`（目前僅 `"ON"` 計入額定功耗）。

3. **在 OM2M 建立容器與初始 `CIN`**：
   - 重跑 `uv run om2m-init` 即可冪等建立 `Actuators/AirPurifier/DATA` 與初始 `OFF` `CIN`。
   - 或手動執行 `curl`（依序 `ty=3` 建立 `AirPurifier`、`DATA`，再以 `ty=4` 寫入 `{"device":"AirPurifier","action":"OFF"}`）。

4. **（選用）在 Web Dashboard 顯示新裝置卡片**：
   - 開啟 [dashboard/static/app.js](dashboard/static/app.js)，將 `"AirPurifier"` 加入 `EXTRA_DEVICES`，並在 `DEVICE_LABELS` 加入 `AirPurifier: "清淨機 Purifier"`。
   - **重要**：修改 `dashboard/static/` 後請執行 `uv run build-pages` 同步更新 `docs/`，且勿在靜態檔案中加入任何 `http://` 或 `https://` 字串。

### 7.3 加入自訂語意規則（與安全規則）

#### 方式 1：Path B（Python Webhook Bridge）
開啟 [coordinator/om2m_bridge.py](coordinator/om2m_bridge.py)，在 `OM2MBridge.evaluate_sensor_rules()` 新增條件判斷：

```python
pm25 = sensors.get("PM25")
if pm25 is not None and pm25 > 35.0:
    rules.append(
        Rule(
            rule_id="R_PURIFIER",
            target_device="AirPurifier",
            action="ON",
            base_priority=0.75,      # 0.0–1.0（建議：安全 1.0 / 健康 0.85 / 舒適 0.65 / 照明 0.60 / 便利 0.35）
            base_weight=7.0,         # 選用：校準權重基準
            sensor_value=pm25,       # 目前感測數值
            threshold=35.0,          # 觸發門檻
            max_deviation=65.0,      # 用於計算緊急度 U(t) = min(1, |v - θ| / Δmax)
            reference_urgency=0.5,   # 選用：參考緊急度
            is_boolean_sensor=False, # 若為 PIR 等布林感測器設為 True（固定 U(t) = 0.5）
            is_safety_critical=False,# 若為安全／過載保護規則設為 True（加 +5.0 且可突破冷卻鎖）
            description="PM2.5 超標開啟空氣清淨機 (PM25 > 35)",
        )
    )
```

#### 方式 2：Path A（SPARQL / Java Semantic IPE）
`POST /api/v1/coordinate` 與 `SemanticIpeBridge.fromSparqlRows()` 本身即接受**任意自訂的 `rule_id` 與 `target_device`**，無需修改 Java 程式碼；只需在 [om2m_integration/sample_rules.sparql](om2m_integration/sample_rules.sparql) 的 `WHERE` 區塊新增一段 `UNION`：

```sparql
  UNION
  # R_PURIFIER: High PM2.5 (> 35 ug/m3) -> AirPurifier ON (250 W)
  {
    ?obs sosa:observedProperty iot:PM25 ;
         sosa:hasSimpleResult ?sensor_value .
    FILTER (?sensor_value > 35.0)
    BIND ("R_PURIFIER" AS ?rule_id)
    BIND ("AirPurifier" AS ?target_device)
    BIND ("ON" AS ?action)
    BIND (0.75 AS ?base_priority)
    BIND (35.0 AS ?threshold)
    BIND (65.0 AS ?max_deviation)
    BIND (false AS ?is_safety_critical)
  }
```

### 7.4 加入跨裝置語意衝突（Semantic Conflicts）

同一裝置的直接衝突（如 `AirPurifier ON` vs `AirPurifier OFF`）會由系統**自動產生**。若要宣告跨裝置環境拮抗（例如「開清淨機」與「開窗」互斥），請開啟 [coordinator/conflict_graph.py](coordinator/conflict_graph.py)，於 `_RAW_SEMANTIC_PAIRS` 新增配對：

```python
_RAW_SEMANTIC_PAIRS: list[tuple[ActionKey, ActionKey]] = [
    (("AC", "ON"), ("Window", "OPEN")),
    (("Heater", "ON"), ("AC", "ON")),
    (("Heater", "ON"), ("Window", "OPEN")),
    (("Dehumidifier", "ON"), ("Window", "OPEN")),
    (("Humidifier", "ON"), ("Dehumidifier", "ON")),
    (("AirPurifier", "ON"), ("Window", "OPEN")),  # 新增（自動對稱生效）
]
```

`_symmetrize_conflicts()` 會自動建立雙向無向衝突邊。

### 7.5 擴充後快速驗證

```bash
# 1. 預覽並套用新增的 OM2M 資源與訂閱（既有資源會自動跳過）
uv run om2m-init --dry-run --with-subscriptions
# 無 uv 環境：
# python -m scripts.om2m_bootstrap --dry-run --with-subscriptions

uv run om2m-init --with-subscriptions
# 無 uv 環境：
# python -m scripts.om2m_bootstrap --with-subscriptions

# 2. 不寫入 CSE，直接驗證新規則是否正確觸發與求解
curl -X POST "http://127.0.0.1:8000/api/v1/om2m/notify?dry_run=true" \
  -H "Content-Type: application/json" \
  -d '{"m2m:sgn":{"sur":"/mn-cse/mn-name/Sensors/PM25/DATA/SubCoordinator","nev":{"rep":{"m2m:cin":{"con":"60.0"}}}}}'

# 3. 執行自動化測試套件確認未破壞既有行為
uv run pytest -v
# 無 uv 環境：
# python -m pytest -v
```

---

## 第 8 章｜日常重置、Headers 速查與排錯指南

### 8.1 重置狀態
- **僅重置 Sidecar 等待佇列**：
  ```bash
  curl -X POST http://127.0.0.1:8000/api/v1/reset
  ```
- **重啟乾淨的 Eclipse OM2M 後**：預設 H2 資料庫重置為空，只需重新啟動 `IN-CSE` → `MN-CSE` → `uv run start` → `uv run om2m-init --with-subscriptions` 即可恢復完整環境。

### 8.2 oneM2M HTTP Headers 速查

| 資源類型 | `Content-Type` | 必要認證 Header |
| :--- | :--- | :--- |
| Application Entity (`AE`) | `application/json;ty=2` | `X-M2M-Origin: admin:admin` |
| Container (`CNT`) | `application/json;ty=3` | `X-M2M-Origin: admin:admin` |
| ContentInstance (`CIN`) | `application/json;ty=4` | `X-M2M-Origin: admin:admin` |
| Subscription (`SUB`) | `application/json;ty=23` | `X-M2M-Origin: admin:admin` |

### 8.3 常見排錯對照表

| 現象 / 錯誤 | 常見原因 | 處理方式 |
| :--- | :--- | :--- |
| **`MN -> IN Registration` 為 `404`** | `MN-CSE` 比 `IN-CSE` 早啟動，或 `config.ini` 遠端位址不符 | 先停用 `MN-CSE`，確認 `IN-CSE (:8080)` 已就緒後再重啟 `MN-CSE` |
| **`SUB` 註冊失敗 / `vrq` 逾時** | Sidecar 未啟動，或 `OM2M_NOTIFY_URL` 對 OM2M 不可達 | 先執行 `uv run start` 確認 `/api/v1/health` 正常；跨主機/Docker 請修改 `.env` 中的 `OM2M_NOTIFY_URL` |
| **`HTTP 401 / 403`** | `X-M2M-Origin` 與 CSE ACP 權限設定不符 | 確認 `.env` 的 `OM2M_ORIGIN`（或 `OM2M_IN_ORIGIN` / `OM2M_MN_ORIGIN`） |
| **`HTTP 409 Conflict`** | 資源名稱 (`rn`) 已存在 | 正常現象；`uv run om2m-init` 會自動標示 `[EXISTS]` 並跳過 |
| **Eclipse OM2M 啟動報錯 / OSGi 異常** | 使用了 Java 11 / 17 / 21 等非 Java 8 環境 | 切換 `JAVA_HOME` 至 **JDK 1.8** 後重新啟動 |
| **Port `8080` / `8282` / `8000` 被佔用** | 前一次行程未關閉 | 以 `lsof -i :8080 -i :8282 -i :8000` 查出 PID 並結束，或改用 `.env` / `--port` 指定其他埠號 |
| **Dashboard 顯示 `Fallback Mock`** | 取消勾選 `Mock OM2M` 但目標 CSE 暫時無法連線 | 系統自動降級保留介面可用性；點開右上角 **「OM2M 連線」** → **「測試連線」** 排查原因 |
