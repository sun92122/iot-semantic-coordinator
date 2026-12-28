# GitHub Pages 部署與設定教學指南

本專案的 Web Demo Dashboard 已升級為**雙模式自動偵測架構**：
- **本機模式 (`Sidecar Live`)**：執行 `uv run start` 時自動連接 Python FastAPI + OR-Tools 後端求解器。
- **GitHub Pages 靜態模式 (`GitHub Pages Static`)**：部署至 GitHub Pages 後，無需任何 Python 伺服器，直接透過瀏覽器內的純 JavaScript 精確求解引擎（[static_engine.js](dashboard/static/static_engine.js)）即時計算 5 組 Baseline 與全部 5 個劇本！

> ✅ 靜態發布目錄已事先建置完成於 [`docs/`](docs/)（內含 `.nojekyll`、本機版 Chart.js / Cytoscape.js、5 劇本精確求解器、12 步簡報與提詞窗、以及 24h 實驗數據 JSON 與圖表 SVG/PNG）。

---

## 步驟 1：建立 GitHub Repository

1. 登入 GitHub，點擊右上角 **`+` → `New repository`**。
2. 填入 Repository 名稱（例如 `iot-semantic-coordinator`）。
3. 選擇 **`Public`**（GitHub 免費帳號需設為 Public 才能開啟 GitHub Pages）。
4. **不要**勾選 README / .gitignore / License（專案內已備妥），點擊 **`Create repository`**。

---

## 步驟 2：將專案推送到 GitHub

在專案根目錄 `/Users/sun92122/Documents/IOT/FINAL` 開啟終端機執行：

```bash
git init -b main
git add .
git commit -m "feat: add IoT semantic coordinator, demo dashboard, and GitHub Pages build"
git remote add origin https://github.com/<你的GitHub帳號>/<你的Repo名稱>.git
git push -u origin main
```

---

## 步驟 3：開啟 GitHub Pages（二選一）

### 方法 A：最簡單（Deploy from a branch — 推薦）
1. 進入該 GitHub Repository 頁面，點擊 **`Settings`** → 左側欄 **`Pages`**。
2. 在 **`Build and deployment` → `Source`** 選擇 **`Deploy from a branch`**。
3. **`Branch`** 選擇 **`main`**，資料夾選擇 **`/docs`**，點擊 **`Save`**。
4. 等待約 **30–60 秒**重新整理頁面，上方會出現部署完成的網址：
   - **主展示網頁**：`https://<你的GitHub帳號>.github.io/<你的Repo名稱>/`
   - **雙螢幕講師提詞窗**：`https://<你的GitHub帳號>.github.io/<你的Repo名稱>/presenter.html`

### 方法 B：使用 GitHub Actions（已內建 Workflow）
1. 本專案已內建 [`.github/workflows/deploy-pages.yml`](.github/workflows/deploy-pages.yml)。
2. 進入 **`Settings` → `Pages` → `Source`** 選擇 **`GitHub Actions`**。
3. 推送至 `main` 分支（或到 **`Actions`** 分頁手動按 `Run workflow`），GitHub 會自動部署 `docs/`。

---

## 步驟 4：現場報告與後續更新

### 報告使用方式
- 直接打開 `https://<你的GitHub帳號>.github.io/<你的Repo名稱>/`：
  - 右上角會顯示藍色 **`GitHub Pages Static`** 標籤，表示已啟用瀏覽器內建精確求解器。
  - 所有 **5 組 Baseline**、**劇本 1–5**、**滑桿動態調參**、**12 步 PPT 快捷鍵（`←` / `→` / `Space` / `N` / `P` / `R`）**、**雙螢幕提詞窗（`presenter.html`）** 與 **Benchmark 圖表** 皆 100% 正常互動！
  - 連斷網也不會壞（無任何外部 CDN 依賴）。

### 若日後修改了 UI 或重跑模擬數據，如何同步更新？
```bash
# （如有重跑模擬數據）
uv run iot-simulate
uv run iot-plot

# 重新建置 docs/ 靜態網站包
uv run --no-sync python scripts/build_gh_pages.py

# 提交並推送，GitHub Pages 會自動更新
git add docs dashboard simulator/results
git commit -m "chore: rebuild GitHub Pages static bundle"
git push
```

---

## 常見問題排解

| 問題 | 處理方式 |
| :--- | :--- |
| 開啟網址顯示 404 | 確認 `Settings → Pages` 已選 **`main`** 分支與 **`/docs`** 資料夾，並等待 1–2 分鐘完成首次部署。 |
| 樣式或圖表沒載入 | 確認 `docs/.nojekyll` 存在（專案建置腳本已自動產生）且網址結尾包含斜線 `/`（例如 `.../iot-semantic-coordinator/`）。 |
| 想改用本機 Python 後端連線 | 在本機執行 `uv run start`，改開 `http://127.0.0.1:8000/ui/`，右上角會自動偵測並顯示綠色 **`Sidecar Live`**。 |
