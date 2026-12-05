from __future__ import annotations

from typing import Any, Dict

import streamlit as st

DEFAULT_LANG = "zh-Hant"
_LANG_LABELS = {"zh-Hant": "繁體中文", "en": "English"}

_MESSAGES: Dict[str, Dict[str, str]] = {
    "zh-Hant": {
        "page_title": "恆指期權月度策略看板",
        "app_title": "恆指期權月度策略看板",
        "app_caption": "辨識 Call/Put 牆 · 三盤共振 · 技術面輔助 · 純看板不下單",
        "theory_expander": "📘 理論與系統說明",
        "theory_body": """
**1. 系統在做什麼**

月度恆指期權波段：觀察資金在行權價上的堆積，找出上方 **Call 牆（阻力）**、下方 **Put 牆（支撐）**。區間內偏賣方收租（SP/SC），牆被突破時偏買方順勢（LC/LP）。本頁僅為 **數據看板**，無下單接口。

**2. 核心指標**

| 名稱 | 含義 |
|------|------|
| **OIC** | OI × 最新價 × **50**（港元） |
| **ΔOI** | 今日 OI − 昨日 OI（需日快照；OI 常為 T-1） |
| **牆** | 現價上方 OIC Top Call / 下方 Top Put |

**3. 主力方向（無逐筆時）**

- Call：ΔOI>0 價漲 **LC**；ΔOI>0 價跌 **SC**
- Put：ΔOI>0 價跌 **SP**；ΔOI>0 價漲 **LP**
- ΔOI<0 → 平倉

**4. 三盤共振**

**近月 / 次月 / 季月** 各算牆位；阻力與支撐中心大致對齊時標 **共振**。

**5. 技術與紫微**

日 K：RSI、SMA89；**9:15–9:30** 僅觀察。紫微為人工備忘，交叉驗證，非下單依據。

**6. 邊界**

數據滯後、無逐筆；請自行止損與合規判斷。
""",
        "sidebar_conn": "連接與模式",
        "mock_toggle": "演示數據（無 OpenD）",
        "opend_host": "OpenD Host",
        "opend_port": "OpenD Port",
        "buy_ratio": "主動買佔比 r（無逐筆時假設）",
        "save_snap": "刷新後保存今日 OI 快照",
        "ziwei_header": "紫微斗數 · 十二宮",
        "ziwei_placeholder": "例：12/5 行權 22000 LP 觀察",
        "ziwei_help": "備忘（日期 ↔ 行權價 ↔ 操作）",
        "ziwei_how_expander": "紫微如何配合期權",
        "ziwei_how_body": """
**紫微斗數在做什麼（簡要）**

命盤由 **十二宮** 圍繞而成，再配合 **大限 / 流年 / 流日** 與 **四化** 看時機。**完整排盤需生辰**；本看板 **不自動排盤**，僅用手標 **十二宮 + 中心流日** 做交叉驗證。

**注意**

- 命盤上的 **4–13、14–23…** 是 **十年大限年齡**，不是行權價。
- **22xxx / 21xxx** 才是期權合約代碼；行權價請寫實際點數（如 22000）。

**十二宮與恆指期權**

| 宮 | 期權常對應視角 |
|----|----------------|
| **命宮** | 當日整體格局 |
| **財帛** | 資金、權利金盈虧 |
| **官祿** | 趨勢強弱 |
| **遷移** | 恒指外圍波動 |
| **僕役** | 大戶 / 對手氣氛 |
| **疾厄** | 波動與壓力 |
| **田宅** | 持倉、區間盤 |
| **福德** | 心態、是否加碼 |

與 **Call/Put 牆、三盤共振** 並看：技術多 + 財帛/官祿/遷移標吉 → 上調信心；疾厄凶或反向 → 觀望。**盤面為示範布局（命宮在午）**，你的命盤會旋轉，請以自行排盤為準按宮名標注。
""",
        "ziwei_face_caption": "十二宮盤面（手標吉凶；中心填流日）",
        "ziwei_center_label": "流日",
        "ziwei_center_help": "流日 / 四化備忘",
        "ziwei_center_placeholder": "例：流日在財帛、化忌",
        "ziwei_mood_neutral": "—",
        "ziwei_mood_good": "吉",
        "ziwei_mood_bad": "凶",
        "ziwei_mood_wait": "觀望",
        "ziwei_palace_mood": "{palace}",
        "palace_short_ming": "命宮",
        "palace_short_siblings": "兄弟",
        "palace_short_spouse": "夫妻",
        "palace_short_children": "子女",
        "palace_short_wealth": "財帛",
        "palace_short_health": "疾厄",
        "palace_short_travel": "遷移",
        "palace_short_friends": "僕役",
        "palace_short_career": "官祿",
        "palace_short_property": "田宅",
        "palace_short_fortune": "福德",
        "palace_short_parents": "父母",
        "ziwei_disclaimer": "僅供交叉驗證，非買賣信號；注意確認偏誤。",
        "sidebar_foot": "合約乘數 {mult}；OI 為 T-1 披露。",
        "fetching": "拉取行情與期權鏈…",
        "fetch_fail": "數據獲取失敗：{err}",
        "fetch_hint": "本機實盤（原可用方式）：① `ssh -L 11111:127.0.0.1:11111 root@<ECS>`  ② Secrets `FUTU_HOST=127.0.0.1`、`ENABLE_LIVE_OPEND=true`  ③ `streamlit run app.py`",
        "cloud_no_opend": "富途 OpenD 無法由 **Streamlit 官方公網** 連到您阿里雲上的 OpenD（富途對公網雲主機限制極嚴，且 Cloud 也連不到您內網 11111）。此處已停用實盤拉取，僅展示演示數據。實盤請用 **本機 + SSH 隧道** 或 **ECS 同機跑 Streamlit**。",
        "live_mode_banner": "實盤模式：經本機 SSH 隧道連 OpenD（127.0.0.1:11111）",
        "btn_manual_refresh": "🔄 手動刷新數據",
        "click_refresh_prompt": "請點上方 **🔄 手動刷新數據** 連接 ECS OpenD（首次進入不會自動長時間佔用頁面）。",
        "app_build": "版本 build {build}",
        "connect_ecs_opend": "連接 ECS OpenD 獲取數據",
        "connect_ecs_hint": "OpenD 位址由 Streamlit Secrets 設定；頁頂「🔄 手動刷新數據」可重連。",
        "secrets_mock_banner": "目前為 Secrets 演示模式（USE_MOCK_DATA=true）",
        "fetch_timeout": "連接 OpenD 逾時（{seconds}s）：{host}:{port}。請檢查 ECS 安全組是否開放 11111、OpenD 是否運行。",
        "last_fetch_ok": "行情已更新 · {time} · {endpoint}",
        "last_fetch_mock": "演示數據 · {time}",
        "data_source_live": "數據來源：ECS OpenD 實時",
        "data_source_mock": "數據來源：演示數據",
        "no_chain": "未取得期權鏈。",
        "snap_loaded": "已載入 OI 快照：{day}（用於 ΔOI）",
        "oic_how_read_expander": "如何看 OIC 期權牆圖",
        "oic_how_read_body": """
- **紅色向上**：該行權價 **Call** 持倉金額 **OIC**（OI × 最新價 × 50），越高代表上方 **阻力** 越厚。
- **綠色向下**：**Put** OIC，越高代表下方 **支撐** 越厚（圖為鏡像，專業看板常這樣對比）。
- **虛線「現價」**：恆指現位；其 **上方最高 Call 柱** 多為 **Call 牆**，**下方最高 Put 柱** 為 **Put 牆**（右側 Top 列表與頂部指標一致）。
- **範圍**：現價左右各約 **15 檔**行權價（與常見期權鏈 ±ATM 視窗類似），避免遠價空檔把柱子拉散。
- **不是預言**：牆表示持倉堆積，價格仍可突破；需結合 ΔOI、技術面與止損。
""",
        "table_caption": "下表為上圖與熱力圖的 **同一批合約明細**（可排序）；欄位含行權價、OI、OIC、ΔOI、流向標籤等。",
        "metric_spot": "恆指現價",
        "metric_call_wall": "最近 Call 牆",
        "metric_put_wall": "最近 Put 牆",
        "metric_resonance": "三盤共振",
        "yes": "是",
        "no": "否",
        "points": "點",
        "resonance_banner": "**三盤共振**：近月 / 次月 / 季月支撐與阻力區間一致，可信度提示上調。",
        "bull_caption": "近月多空力量佔比（ΔOI×行權價×50，r={r}）：看多 {bull}",
        "board_near": "近月",
        "board_next": "次月",
        "board_quarter": "季月",
        "chart_wall_title": "{board} 期權牆 OIC 分佈",
        "chart_spot": "現價",
        "chart_strike": "行權價",
        "chart_oic_y": "OIC（港元，Put 向下）",
        "chart_heat_title": "{board} ΔOI 熱力",
        "heatmap_section": "熱力圖",
        "heatmap_oi_fallback": "今日 ΔOI 尚無昨日對照，暫以 **OI** 著色；翌日刷新後顯示 ΔOI 熱力。",
        "top_call": "**Top 阻力 Call 牆**",
        "top_put": "**Top 支撐 Put 牆**",
        "tech_header": "技術面擇時",
        "kline_title": "恆指日 K",
        "kline_close": "收盤",
        "footer": "香港時間 {now} · {session} · {source}",
        "session_ok": "9:30 後可出方向",
        "session_wait": "開盤博弈僅觀察",
        "snap_saved": "已寫入 OI 快照 {day}\n`{path}`",
        "res_insufficient_data": "數據不足",
        "res_insufficient_walls": "牆位不足",
        "res_detail": "阻力中心離散 {res:.0f} 點，支撐中心離散 {sup:.0f} 點（閾值 {tol}）",
        "status_no_kline": "無 K 線",
        "status_opening": "開盤博弈時段",
        "status_tech": "技術提示",
        "status_neutral": "中性",
        "hint_opening": "9:15–9:30 建議只觀察，暫不出方向信號。",
        "hint_bounce": "價格貼近 Put 牆且 RSI 超賣，可關注反彈機會（需自行設止損）。",
        "hint_neutral": "RSI14={rsi:.1f}，收盤相對 SMA89 {diff:.0f} 點。",
        "flow_close": "平倉",
    },
    "en": {
        "page_title": "HSI Options Monthly Strategy Board",
        "app_title": "HSI Options Monthly Strategy Board",
        "app_caption": "Call/Put walls · tri-expiry resonance · technicals · data only (no trading)",
        "theory_expander": "📘 Theory & methodology",
        "theory_body": """
**1. Purpose**

Monthly HSI options swing view: open interest by strike reveals **Call walls (resistance)** above and **Put walls (support)** below. Range: favor premium selling (SP/SC); breakout: favor directional long options (LC/LP). **Dashboard only** — no order API.

**2. Metrics**

| Term | Meaning |
|------|---------|
| **OIC** | OI × last × **50** (HKD) |
| **ΔOI** | Today OI − yesterday (needs daily snapshot; OI often T-1) |
| **Walls** | Top Call OIC above spot / Top Put below |

**3. Flow tags (no tick data)**

- Call: ΔOI>0 & up → **LC**; down → **SC**
- Put: ΔOI>0 & down → **SP**; up → **LP**
- ΔOI<0 → Close

**4. Tri-board resonance**

Near / next / quarter month walls aligned → **resonance** flag.

**5. Technicals & Zi Wei**

Daily RSI, SMA89; **9:15–9:30** HK open: observe only. Zi Wei notes are manual cross-check, not signals.

**6. Limits**

Lagged OI, no ticks; use your own risk controls.
""",
        "sidebar_conn": "Connection",
        "mock_toggle": "Demo data (no OpenD)",
        "opend_host": "OpenD Host",
        "opend_port": "OpenD Port",
        "buy_ratio": "Active-buy ratio r (if no ticks)",
        "save_snap": "Save today’s OI snapshot after refresh",
        "ziwei_header": "Zi Wei · twelve palaces",
        "ziwei_placeholder": "e.g. 12/5 strike 22000 LP watch",
        "ziwei_help": "Memo (date ↔ strike ↔ action)",
        "ziwei_how_expander": "Zi Wei with options",
        "ziwei_how_body": """
**Zi Wei in brief**

Twelve palaces, luck cycles, daily layers, and four mutations (Lu/Quan/Ke/Ji) frame **timing**. Birth data is required for a real chart; **this app does not auto-chart** — only **manual tags** on a fixed layout (center = daily / mutations note).

**Note**

- **4–13, 14–23…** = 10-year age cycles, not strikes.
- **22xxx** = contract codes; strikes like 22000.

**Palaces ↔ options (cross-check)**

| Palace | Options lens |
|--------|----------------|
| Life | Day’s overall regime |
| Wealth | Cash flow, P/L |
| Career | Trend strength |
| Travel | External vol, index swings |
| Friends | Counterparty / “big hands” |
| Health | Stress, gap risk |
| Property | Holding / range trade |
| Spouse / Children | Band tactics, legs |
| Fortune | Mindset, sizing |
| Parents / Siblings | News, alignment |

With **Call/Put walls & OI resonance**: technical long + Wealth/Career/Travel “good” → slightly higher conviction; Health “bad” or conflict → wait. Stops stay price-based.

**Layout**

Sidebar shows a **sample face (Life at noon slot)**; your real chart rotates — tag by palace name for today.
""",
        "ziwei_face_caption": "Twelve palaces (tag mood; center = daily note)",
        "ziwei_center_label": "Daily",
        "ziwei_center_help": "Daily / mutations",
        "ziwei_center_placeholder": "e.g. wealth palace, Ji",
        "ziwei_mood_neutral": "—",
        "ziwei_mood_good": "Good",
        "ziwei_mood_bad": "Bad",
        "ziwei_mood_wait": "Wait",
        "ziwei_palace_mood": "{palace}",
        "palace_short_ming": "Life",
        "palace_short_siblings": "Siblings",
        "palace_short_spouse": "Spouse",
        "palace_short_children": "Children",
        "palace_short_wealth": "Wealth",
        "palace_short_health": "Health",
        "palace_short_travel": "Travel",
        "palace_short_friends": "Friends",
        "palace_short_career": "Career",
        "palace_short_property": "Property",
        "palace_short_fortune": "Fortune",
        "palace_short_parents": "Parents",
        "ziwei_disclaimer": "Cross-check only, not trade signals.",
        "sidebar_foot": "Contract multiplier {mult}; OI is T-1.",
        "fetching": "Connecting to OpenD and loading quotes…",
        "fetch_fail": "Failed to load data: {err}",
        "fetch_hint": "Live (supported): SSH tunnel `ssh -L 11111:127.0.0.1:11111 user@ECS`, Secrets `FUTU_HOST=127.0.0.1`, `ENABLE_LIVE_OPEND=true`, then `streamlit run app.py`.",
        "cloud_no_opend": "Futu OpenD cannot be reached from Streamlit Cloud to your ECS. Live fetch is off; demo data only. Use **local + SSH tunnel** or **Streamlit on the same ECS**.",
        "live_mode_banner": "Live mode: OpenD via local SSH tunnel (127.0.0.1:11111)",
        "btn_manual_refresh": "🔄 Refresh data",
        "click_refresh_prompt": "Click **🔄 Refresh data** above to connect ECS OpenD (no blocking auto-fetch on first load).",
        "app_build": "Build {build}",
        "connect_ecs_opend": "Connect ECS OpenD",
        "connect_ecs_hint": "OpenD host/port from Streamlit Secrets; use top refresh to reconnect.",
        "secrets_mock_banner": "Demo mode via Secrets (USE_MOCK_DATA=true)",
        "fetch_timeout": "OpenD connect timeout ({seconds}s): {host}:{port}. Check security group port 11111 and OpenD.",
        "last_fetch_ok": "Updated · {time} · {endpoint}",
        "last_fetch_mock": "Demo data · {time}",
        "data_source_live": "Source: live ECS OpenD",
        "data_source_mock": "Source: demo data",
        "no_chain": "No option chain returned.",
        "snap_loaded": "OI snapshot loaded: {day} (for ΔOI)",
        "oic_how_read_expander": "How to read the OIC wall chart",
        "oic_how_read_body": """
- **Red bars up**: Call **OIC** (OI × price × 50) per strike — thicker stacks above spot = **resistance**.
- **Green bars down**: Put OIC — **support** below spot (mirrored layout, common in pro OI profiles).
- **Dashed spot line**: current HSI; tallest Call above / Put below align with **Call/Put walls** (metrics + right panel).
- **Window**: ~**15 strikes** each side of ATM (standard chain focus), so bars are not stretched by empty far strikes.
- **Not a guarantee**: walls show positioning, not certain stops; use ΔOI, technicals, and stops.
""",
        "table_caption": "Table below is the **same contracts** as the charts (sortable): strike, OI, OIC, ΔOI, flow tags, etc.",
        "metric_spot": "HSI spot",
        "metric_call_wall": "Nearest Call wall",
        "metric_put_wall": "Nearest Put wall",
        "metric_resonance": "Tri-board resonance",
        "yes": "Yes",
        "no": "No",
        "points": "pts",
        "resonance_banner": "**Resonance**: near / next / quarter support & resistance align.",
        "bull_caption": "Near-month bull share (ΔOI×strike×50, r={r}): long bias {bull}",
        "board_near": "Near",
        "board_next": "Next",
        "board_quarter": "Quarter",
        "chart_wall_title": "{board} OIC wall distribution",
        "chart_spot": "Spot",
        "chart_strike": "Strike",
        "chart_oic_y": "OIC (HKD, Puts downward)",
        "chart_heat_title": "{board} ΔOI heatmap",
        "heatmap_section": "Heatmap",
        "heatmap_oi_fallback": "No yesterday ΔOI yet — showing **OI** (orange); refresh tomorrow for ΔOI colors.",
        "top_call": "**Top Call resistance**",
        "top_put": "**Top Put support**",
        "tech_header": "Technical timing",
        "kline_title": "HSI daily",
        "kline_close": "Close",
        "footer": "HK time {now} · {session} · {source}",
        "session_ok": "Signals after 9:30",
        "session_wait": "Open auction: observe only",
        "snap_saved": "OI snapshot saved {day}\n`{path}`",
        "res_insufficient_data": "Insufficient data",
        "res_insufficient_walls": "Insufficient wall levels",
        "res_detail": "Resistance spread {res:.0f} pts, support spread {sup:.0f} pts (limit {tol})",
        "status_no_kline": "No candles",
        "status_opening": "Opening auction",
        "status_tech": "Technical note",
        "status_neutral": "Neutral",
        "hint_opening": "9:15–9:30 HK: observe only, no direction signal.",
        "hint_bounce": "Near Put wall + oversold RSI — watch bounce (set your own stop).",
        "hint_neutral": "RSI14={rsi:.1f}; close vs SMA89 {diff:.0f} pts.",
        "flow_close": "Close",
    },
}

_BOARD_KEYS = {"near": "board_near", "next": "board_next", "quarter": "board_quarter"}


def get_lang() -> str:
    return st.session_state.get("lang", DEFAULT_LANG)


def t(key: str, **kwargs: Any) -> str:
    lang = get_lang()
    template = _MESSAGES.get(lang, {}).get(key) or _MESSAGES["en"].get(key, key)
    return template.format(**kwargs) if kwargs else template


def board_label(label_key: str) -> str:
    msg_key = _BOARD_KEYS.get(label_key, label_key)
    if msg_key in _MESSAGES.get(get_lang(), {}):
        return t(msg_key)
    return t(label_key) if label_key in _MESSAGES.get(get_lang(), {}) else label_key


def render_title_and_lang() -> None:
    if "lang" not in st.session_state:
        st.session_state.lang = DEFAULT_LANG
    labels = list(_LANG_LABELS.values())
    keys = list(_LANG_LABELS.keys())
    idx = keys.index(st.session_state.lang) if st.session_state.lang in keys else 0
    title_col, lang_col = st.columns([5.5, 1])
    with title_col:
        st.title(t("app_title"))
    with lang_col:
        choice = st.selectbox(
            "language",
            labels,
            index=idx,
            label_visibility="collapsed",
        )
    st.session_state.lang = keys[labels.index(choice)]