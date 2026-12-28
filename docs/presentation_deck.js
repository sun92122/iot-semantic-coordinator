/* Offline 12-step PPT-style presentation deck & synchronized Traditional Chinese script. */
window.PRESENTATION_DECK = [
  {
    step: 1,
    act: "Act 0｜系統總覽",
    title: "初始環境與架構介紹",
    durationSec: 25,
    highlightId: "power-card",
    keyMetrics: ["0 W 初始負載", "5+2 家電感測模型", "Sidecar 本機求解"],
    nextCue: "下一頁 → 示範 Lab 7 原版 FCFS 互斥衝突痛點",
    actions: [{ type: "tab", tab: "live" }, { type: "reset" }],
    script:
      "各位老師、同學大家好！這是我們為 oneM2M 智慧教室系統擴充的「資源感知語意規則協調儀表板」。左邊的衝突圖與右側的功率表，背後連接的是我們獨立的 Python FastAPI Sidecar，不修改 oneM2M 標準、也不破壞 Eclipse OM2M 的 OSGi 依賴。目前所有家電都處於 OFF、總功耗 0 W。接下來我會用 5 個連續劇本，直接對比我們的方法和其他 4 組基準方案的差異。"
  },
  {
    step: 2,
    act: "Act 1｜直接衝突",
    title: "劇本 1 Before：FCFS 互斥閃爍",
    durationSec: 30,
    highlightId: "graph-card",
    keyMetrics: ["衝突率 60.0%", "HTTP 請求 5 次", "AC: ON→OFF→OFF→ON"],
    nextCue: "下一頁 → 切換至本系統 Proposed 觀察消解結果",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "1", mode: "fcfs", power_budget_w: 3000 }
    ],
    script:
      "首先是大家熟悉的 Lab 7 極端衝突情境：室溫 32 度、濕度 85%、教室無人而且用電超限，同時觸發 R1 到 R4 四條冷氣規則，以及 R5 燈泡。在原本沒有協調機制的 FCFS 模式下，請看紅框軌跡：冷氣在瞬間收到「開、關、關、開」4 筆互斥的 HTTP 指令，總共送出 5 次請求，衝突率高達 60%，最後冷氣還錯誤地停在開啟狀態，完全取決於封包抵達順序。"
  },
  {
    step: 3,
    act: "Act 1｜直接衝突",
    title: "劇本 1 After：Proposed 衝突圖消解",
    durationSec: 30,
    highlightId: "graph-card",
    keyMetrics: ["衝突率 0.0%", "選出 {R2,R3,R5} (W=15)", "HTTP 去重剩 2 次"],
    nextCue: "下一頁 → 進入劇本 2：5 家電同時搶 3,000 W 供電",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "1", mode: "proposed", power_budget_w: 3000 }
    ],
    script:
      "現在按一鍵切換到我們的 Proposed 系統！衝突圖把 R1/R4 和 R2/R3 之間的互斥邊建構出來，求解器在不到幾毫秒內直接選出總權重 15 的無衝突集合 {R2, R3, R5}。更重要的是，雖然 R2 和 R3 都要求關閉冷氣，但我們的 Action Dispatcher 先做聚合去重，只向 OM2M 送出 2 筆精準指令（AC OFF 與 Lamp ON），衝突率直接降為 0%。"
  },
  {
    step: 4,
    act: "Act 2｜供電上限",
    title: "劇本 2：FCFS 4,300 W 嚴重過載",
    durationSec: 25,
    highlightId: "power-card",
    keyMetrics: ["總需求 4,300 W", "上限 3,000 W 紅線", "OVERLOAD +1,300 W"],
    nextCue: "下一頁 → 看看 Greedy (W/p) 和 Static ILP 會怎麼選",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "2", mode: "fcfs", power_budget_w: 3000 }
    ],
    script:
      "第二個劇本模擬智慧教室 5 項家電同時請求開啟，彼此沒有 ON/OFF 衝突，但總需求高達 4,300 W，遠超教室 3,000 W 的供電上限。在原始 FCFS 模式下，請看功率表直接飆破紅線亮紅燈 OVERLOAD，超載了 1,300 W，實務上就是直接跳電。"
  },
  {
    step: 5,
    act: "Act 2｜他案消融對照",
    title: "劇本 2：Greedy / Static ILP 耗電 2,800 W",
    durationSec: 30,
    highlightId: "comparison-card",
    keyMetrics: ["W = 24（同分）", "耗電 2,800 W", "冷氣 R1 沒開"],
    nextCue: "下一頁 → 切換 Proposed 展示省電平手懲罰項效果",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "2", mode: "greedy_ratio", power_budget_w: 3000 }
    ],
    script:
      "接下來看下方的「5 方案即時決策對比條」！Greedy (W/p) 跟沒有平手懲罰項的 Static-Weight ILP 雖然成功把功率壓在 3,000 W 以內，而且總權重一樣拿到 24 分，但它們選的是 {R2, R3, R4, R5}，總功耗高達 2,800 W，而且教室最需要的大功率冷氣 R1 反而沒開。"
  },
  {
    step: 6,
    act: "Act 2｜省電平手決策",
    title: "劇本 2：Proposed 嚴格省電 2,300 W",
    durationSec: 30,
    highlightId: "comparison-card",
    keyMetrics: ["W = 24（最佳）", "耗電 2,300 W（省 500 W）", "{R3, R5} 進入佇列"],
    nextCue: "下一頁 → 即時將上限滑到 2,000 W 證明動態求解",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "2", mode: "proposed", power_budget_w: 3000 }
    ],
    script:
      "切回我們的 Proposed 系統！因為我們在目標函數中明確加入了微量功耗懲罰項（ε = 10⁻⁵），在同樣都是最高 24 分的平手情況下，數學上保證會挑出最省電的組合 {R1, R2, R4}——總功耗只要 2,300 W，直接比 Greedy 和 Static ILP 省下 500 W！而沒排進去的除濕機 R3 與熱水器 R5 也不會被丟棄，而是安穩地進入下方等待佇列。"
  },
  {
    step: 7,
    act: "Act 2｜動態調參",
    title: "Q&A 即時驗證：供電上限降至 2,000 W",
    durationSec: 25,
    highlightId: "power-card",
    keyMetrics: ["上限 2,000 W", "選出 {R2,R3,R4} (1,600 W)", "W = 21｜AC 入佇列"],
    nextCue: "下一頁 → 劇本 3：跨裝置語意拮抗與雙 AC 去重計費",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "2", mode: "proposed", power_budget_w: 2000 }
    ],
    script:
      "為了證明所有結果都是後端 KCG-ILP 即時算出來的、不是寫死腳本，我們把供電上限滑桿直接降到 2,000 W。系統立刻重算改選 {R2 換氣、R3 除濕機、R4 照明}，總功耗 1,600 W、權重 21，而 1,500 W 的冷氣 R1 自動退到等待佇列。待會 Q&A 如果老師想試任何其他溫度或瓦數，我們都能現場直接拉滑桿算給您看。"
  },
  {
    step: 8,
    act: "Act 3｜語意與聚合",
    title: "劇本 3：跨裝置語意拮抗與雙 AC 去重",
    durationSec: 35,
    highlightId: "graph-card",
    keyMetrics: ["雙 AC 僅計 1,500 W", "排除開窗 & 暖氣", "1,800 W / 2,000 W"],
    nextCue: "下一頁 → 劇本 4A：等待佇列老化與釋放冷氣接棒",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "3", mode: "proposed", power_budget_w: 2000 }
    ],
    script:
      "劇本 3 展示兩個很容易被忽略的進階難題：第一，高溫 R1 和高濕 R2 同時要求「開冷氣」，若沒做聚合層就會誤算成 3,000 W 而被 2,000 W 上限擋掉；我們透過裝置-動作聚合只計費一次 1,500 W！第二，請看圖上的紫色虛線——我們也支援本體論定義的「跨裝置語意衝突」，自動排除開窗 R3 和暖氣 R4。對比下方對照條：FCFS 同時開冷氣、暖氣和窗戶飆到 3,300 W 過載；Greedy (W/p) 因為窗戶 0 W 優先而誤擋掉冷氣；只有我們的方案精準選出 {R1, R2, R5}，1,800 W、0 衝突、2 筆 HTTP 指令。"
  },
  {
    step: 9,
    act: "Act 4｜動態公平性",
    title: "劇本 4A：等待老化 (+10m) 與關冷氣接棒",
    durationSec: 35,
    highlightId: "power-card",
    keyMetrics: ["F(10) = 0.632", "釋放 AC 1,500 W", "自動升至 2,800 W"],
    nextCue: "下一頁 → 劇本 4B：驗證久等 60 分鐘絕不覆寫安全規則",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "2", mode: "proposed", power_budget_w: 3000 },
      { type: "fast_forward", minutes: 5 },
      { type: "fast_forward", minutes: 5 },
      { type: "release_ac", device: "AC" }
    ],
    script:
      "如果只用 Static-Weight ILP 的固定權重，低優先權的熱水器 R5 可能會一直排不到電。在我們的方法裡，等待佇列推進 10 分鐘後，老化因子 F(t) = 1 - e^(-0.1t) 會單調上升到 0.632，提高 R3 和 R5 的動態權重；而且一旦冷氣達到設定溫度自動關閉、釋放出 1,500 W 額度，系統立刻事件驅動重評，將原本在佇列排隊的除濕機 R3 和熱水器 R5 接棒啟動，總負載平順來到 2,800 W / 3,000 W，佇列清空！"
  },
  {
    step: 10,
    act: "Act 4｜安全底線",
    title: "劇本 4B：久等 60 分鐘絕不覆寫安全規則",
    durationSec: 30,
    highlightId: "graph-card",
    keyMetrics: ["F(60) ≈ 0.998 飽和", "R_SAFE W = 5.62", "安全保護 100% 勝出"],
    nextCue: "下一頁 → 劇本 5：門檻震盪防抖動與安全破鎖",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "4", mode: "proposed", power_budget_w: 3000 }
    ],
    script:
      "很多評審會問：「那熱水器或冷氣等了很久，權重會不會無限膨脹，反過來把過載保護壓過去？」我們用劇本 4 直接回答！這裡刻意讓冷氣與熱水器都等待了整整 60 分鐘，因為我們採用有界指數飽和函數，老化因子 F(60) 嚴格鎖在 0.998 以內，總權重最多只有 0.87；而用電超限的安全規則 R_SAFE 享有獨立安全加成 M_safe = +5.0（總權重 5.62），絕對壓倒性關閉冷氣，同時在釋放額度後安全地接通熱水器與照明（2,000 W）。"
  },
  {
    step: 11,
    act: "Act 5｜抗震盪穩定度",
    title: "劇本 5：門檻震盪防抖動與安全破鎖",
    durationSec: 35,
    highlightId: "thrashing-card",
    keyMetrics: ["Static ILP：6 次切換", "Proposed：僅 2 次", "第 6 步安全破鎖"],
    nextCue: "下一頁 → 切換 24 小時完整 Benchmark 總覽收尾",
    actions: [
      { type: "tab", tab: "live" },
      { type: "scenario", id: "5", mode: "proposed", power_budget_w: 3000 }
    ],
    script:
      "第五個劇本看壓縮機保護：當室溫在 26.5°C 門檻附近連續 5 分鐘上下雜訊抖動（26.8 → 26.2 → 26.9 → 26.1 → 26.7°C），請看時間軸：沒有冷卻機制的 FCFS 與 Static-Weight ILP 每一分鐘都在頻繁開關冷氣（總共切換 6 次！）；而我們的 Proposed 結合切換懲罰 λ 與 300 秒冷卻鎖定，在前 5 步保持穩定零抖動，只在最後第 6 步突發 3,350 W 安全過載時，允許安全規則「立即突破冷卻鎖定」關閉冷氣——兼顧硬體壽命與用電安全！"
  },
  {
    step: 12,
    act: "Act 6｜實驗總結",
    title: "24 小時 5 組 Baseline 完整評估",
    durationSec: 35,
    highlightId: "bench-table-card",
    keyMetrics: ["0.00% 衝突｜0 過載", "延遲 0.29 ms", "Sw/hr -40.5%｜Wait -56.7%"],
    nextCue: "簡報結束 — 歡迎老師與同學提問（Q&A 可隨時拉動滑桿）",
    actions: [{ type: "tab", tab: "bench" }],
    script:
      "最後是我們在 24 小時、1,440 分鐘閉迴路智慧教室模擬的完整量化數據。在 5 組 Baseline 的消融對比中，Proposed Method 同時達成 0.00% 衝突率與 0 次過載（相較 FCFS 323 次過載），平均決策延遲只有 0.29 毫秒，切換次數從 Static-Weight ILP 的 19.33 次/小時大降到 11.50 次/小時（降幅 40.5%），滿足率最高達 99.6%，最長等待時間從 30 分鐘縮短至 13 分鐘（縮短 56.7%）；而且規則擴展到 N=30 也只要 1.31 毫秒，超過 100 條會自動切換備援求解器。以上是我們的 Demo，歡迎老師與同學提問！"
  }
];
