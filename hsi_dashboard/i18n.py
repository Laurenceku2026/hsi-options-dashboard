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
        "ziwei_header": "紫微斗數 · 九宮標注",
        "ziwei_placeholder": "例：12/5 行權 22000 LP 觀察",
        "ziwei_help": "備忘（日期 ↔ 行權價 ↔ 操作）",
        "ziwei_how_expander": "紫微如何配合期權",
        "ziwei_how_body": """
**紫微斗數在做什麼（簡要）**

以命盤 **十二宮**、**大限流年流日** 與 **四化** 看「時間氣場」，補足 OI/資金看不到的盲點（例如大戶壓盤節奏）。**完整排盤需生辰**，本看板 **不自動排盤**，只用九宮做 **當日手動標注**。

**數字別搞錯（你文檔中的口徑）**

- 命盤上的 **4–13、14–23…** 是 **十年大限年齡**，不是行權價。
- **22xxx / 21xxx** 才是期權合約代碼；行權價請寫實際點數（如 22000）。

**九宮格怎麼配合期權**

洛書九宮 **4–9–2 / 3–5–7 / 8–1–6** 作「方位 + 角色」備忘，與主畫面 **Call/Put 牆、三盤共振** 交叉驗證：

| 位置 | 可對應期權視角 |
|------|----------------|
| **上排 4·9·2** | 上方壓力 / Call 牆區間 |
| **下排 8·1·6** | 下方支撐 / Put 牆區間 |
| **中 5** | 當日恆指核心區間 |
| **震 3 / 兌 7** | 早段上攻 vs 尾段收斂 |

每格標 **吉 / 凶 / 觀望**：若技術面貼 Put 牆 + OI 共振為多，而流日窗格亦偏吉 → **加重信心**；若凶 → **只做觀察、縮倉**。仍以技術止損為準，避免事後歸因。

**共振（紫微 × 市場）**

市場方向（牆位/ΔOI/共振）與你標的 **流日時間窗** 同向 → 側欄心裡記「紫微共振」；不一致 → 降權、不下單。
""",
        "ziwei_grid_caption": "洛書九宮（手標當日吉凶，非自動命盤）",
        "ziwei_mood_neutral": "—",
        "ziwei_mood_good": "吉",
        "ziwei_mood_bad": "凶",
        "ziwei_mood_wait": "觀望",
        "ziwei_cell_mood": "宮位 {num}",
        "palace_4": "巽",
        "palace_9": "離",
        "palace_2": "坤",
        "palace_3": "震",
        "palace_5": "中宮",
        "palace_7": "兌",
        "palace_8": "艮",
        "palace_1": "坎",
        "palace_6": "乾",
        "ziwei_disclaimer": "僅供交叉驗證，非買賣信號；注意確認偏誤。",
        "sidebar_foot": "合約乘數 {mult}；OI 為 T-1 披露。",
        "fetching": "拉取行情與期權鏈…",
        "fetch_fail": "數據獲取失敗：{err}",
        "fetch_hint": "請確認 OpenD 已啟動；本機須 SSH 隧道：`ssh -L 11111:127.0.0.1:11111 root@<伺服器>`",
        "no_chain": "未取得期權鏈。",
        "snap_loaded": "已載入 OI 快照：{day}（用於 ΔOI）",
        "snap_missing": "尚無歷史 OI 快照，ΔOI 顯示為 0；勾選側欄保存後次日可計算增減。",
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
        "top_call": "**Top 阻力 Call 牆**",
        "top_put": "**Top 支撐 Put 牆**",
        "tech_header": "技術面擇時",
        "kline_title": "恆指日 K",
        "kline_close": "收盤",
        "footer": "香港時間 {now} · 快取 {ttl}s · {session}",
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
        "ziwei_header": "Zi Wei · 9-grid notes",
        "ziwei_placeholder": "e.g. 12/5 strike 22000 LP watch",
        "ziwei_help": "Memo (date ↔ strike ↔ action)",
        "ziwei_how_expander": "Zi Wei with options",
        "ziwei_how_body": """
**What Zi Wei does (short)**

Twelve palaces, luck cycles, daily stars, and mutations describe **timing mood** — gaps OI cannot show. Full charts need birth data; **this app does not auto-chart**. The 9-grid is **manual tags only**.

**Numbers**

- **4–13, 14–23…** on a chart = **10-year age cycles**, not strikes.
- **22xxx** = option codes; write real strikes (e.g. 22000).

**9-grid ↔ options**

Luo Shu layout **4–9–2 / 3–5–7 / 8–1–6** with main **Call/Put walls & resonance**:

| Row | Options lens |
|-----|----------------|
| Top 4·9·2 | Upside pressure / Call wall zone |
| Bottom 8·1·6 | Support / Put wall zone |
| Center 5 | Today’s HSI core range |
| 3 / 7 | Open push vs late session |

Tag each cell **good / bad / wait**. Align with walls + OI resonance → raise confidence; conflict → observe only. Always use technical stops.

**Resonance**

Market bias matches your tagged day window → mental “Zi Wei resonance”; else down-weight.
""",
        "ziwei_grid_caption": "Luo Shu 9-grid (manual; not auto chart)",
        "ziwei_mood_neutral": "—",
        "ziwei_mood_good": "Good",
        "ziwei_mood_bad": "Bad",
        "ziwei_mood_wait": "Wait",
        "ziwei_cell_mood": "Cell {num}",
        "palace_4": "Xun",
        "palace_9": "Li",
        "palace_2": "Kun",
        "palace_3": "Zhen",
        "palace_5": "Center",
        "palace_7": "Dui",
        "palace_8": "Gen",
        "palace_1": "Kan",
        "palace_6": "Qian",
        "ziwei_disclaimer": "Cross-check only, not trade signals.",
        "sidebar_foot": "Contract multiplier {mult}; OI is T-1.",
        "fetching": "Loading quotes and option chains…",
        "fetch_fail": "Failed to load data: {err}",
        "fetch_hint": "Ensure OpenD is running; locally use SSH tunnel: `ssh -L 11111:127.0.0.1:11111 user@server`",
        "no_chain": "No option chain returned.",
        "snap_loaded": "OI snapshot loaded: {day} (for ΔOI)",
        "snap_missing": "No OI history yet — ΔOI is 0 until you save snapshots on refresh.",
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
        "top_call": "**Top Call resistance**",
        "top_put": "**Top Put support**",
        "tech_header": "Technical timing",
        "kline_title": "HSI daily",
        "kline_close": "Close",
        "footer": "HK time {now} · cache {ttl}s · {session}",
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