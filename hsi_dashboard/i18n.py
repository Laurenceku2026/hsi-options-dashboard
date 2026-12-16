from __future__ import annotations

import re
import textwrap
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

**4b. 成交額方向分佈（流量）**

每盤另有一張 **成交額 / 成交量按行權價（每檔 200 點）** 的雙向柱：**LC+SP 看漲（上）/ LP+SC 看跌（下）**。用 A/B/X（主動買 / 賣 / 中性）拆當日成交，回答「資金今天打去哪」；**與 OIC 存量互補、不可相加**。已開通港股期權 LV2，逐筆讀取真實 A/B/X 佔比；無逐筆樣本的合約才以合約價漲跌 + r 近似。

**5. 技術與紫微**

日 K：RSI、SMA89；**9:15–9:30** 僅觀察。紫微為人工備忘，交叉驗證，非下單依據。

**6. 邊界**

數據滯後、無逐筆；請自行止損與合規判斷。
""",
        "sidebar_conn": "連接與模式",
        "opend_host": "OpenD Host",
        "opend_port": "OpenD Port",
        "buy_ratio": "主動買佔比 r（無逐筆時假設）",
        "buy_ratio_hint": "拖動 r 會即時更新下方表格 **流向標籤** 與多空佔比；r=50% 時為 ΔOI+價格矩陣（LC/SC/SP/LP）。",
        "buy_ratio_state_full": "逐筆覆蓋 **{total}/{total}**：全部合約均有真實 A/B/X，此項已停用（r 不生效）。",
        "buy_ratio_state_partial": "逐筆覆蓋 **{real}/{total}**：r 僅作用於 **{missing} 個無逐筆合約** 的 A/B/X 近似。",
        "buy_ratio_state_none": "目前無可用逐筆（0/{total}）：A/B/X 全為近似，r 為唯一方向口徑。",
        "buy_ratio_state_empty": "尚未載入數據；點「🔄 手動刷新數據」後顯示逐筆覆蓋狀態。",
        "buy_ratio_legacy_note": "另：r 仍會影響「流向標籤」與「多空佔比」— 兩者為 ΔOI 舊算法，與 A/B/X 口徑不同，僅供對照。",
        "save_snap": "刷新後保存今日 OI 快照",
        "ziwei_header": "紫微斗數 · 十二宮",
        "ziwei_placeholder": "例：12/5 行權 22000 LP 觀察",
        "ziwei_help": "備忘（日期 ↔ 行權價 ↔ 操作）",
        "ziwei_how_expander": "紫微如何配合期權",
        "ziwei_how_body": """
**紫微斗數在做什麼（簡要）**

命盤由 **十二宮** 圍繞而成，再配合 **大限 / 流年 / 流日** 與 **四化** 看時機。**完整排盤需生辰**；本看板 **不自動排盤**，僅用手標 **十二宮 + 中心流日** 做交叉驗證。

**顯示方式**

以數據視角的**新名為主**，原紫微宮名以括號小字標註（如「資金流（原：財帛）」）；側欄格子空間有限，新名在上、舊名以小字置於下方。4 個無對應數據的宮位標為「自訂 A–D」，保留人工填寫。**盤面為示範布局（命宮在午）**，你的命盤會旋轉，請以自行排盤為準按宮名標注。

**十二宮與恆指期權**

| 新名 | 原宮名 | 期權常對應視角 |
|------|--------|----------------|
| **開盤節奏** | 命宮 | 三盤共振 / 9:30 時段 |
| **資金流** | 財帛 | 看漲側佔比 / LC−SP 淨額 |
| **趨勢** | 官祿 | 收盤 / SMA89 / MACD |
| **三盤分歧** | 遷移 | 三盤資金流分歧 |
| **數據品質** | 僕役 | LV2 逐筆覆蓋率 |
| **波動** | 疾厄 | RSI14 / ΔOI 熱力 |
| **區間** | 田宅 | 現價距雙牆 |
| **綜合** | 福德 | 同向維數 |
| **自訂 A–D** | 兄弟／夫妻／子女／父母 | 無對應數據，人工填寫 |

與 **Call/Put 牆、三盤共振** 並看：技術多 + 資金流/趨勢/三盤分歧標吉 → 上調信心；波動凶或反向 → 觀望。
""",
        "ziwei_face_caption": "十二宮盤面（新名為主、小字為原宮名；中心填流日）",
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
        "palace_new_ming": "開盤節奏",
        "palace_new_siblings": "自訂 A",
        "palace_new_spouse": "自訂 B",
        "palace_new_children": "自訂 C",
        "palace_new_wealth": "資金流",
        "palace_new_health": "波動",
        "palace_new_travel": "三盤分歧",
        "palace_new_friends": "數據品質",
        "palace_new_career": "趨勢",
        "palace_new_property": "區間",
        "palace_new_fortune": "綜合",
        "palace_new_parents": "自訂 D",
        "ziwei_name_full": "{new}（原：{old}）",
        "ziwei_name_hint": "新名為主，括號內小字為原紫微宮名。",
        "ziwei_col_ready": "就緒",
        "ziwei_col_reason": "缺數據原因",
        "ziwei_ready_yes": "是",
        "ziwei_ready_no": "否",
        "ziwei_col_generated": "生成時間 (HK)",
        "ziwei_col_scope": "口徑",
        "ziwei_scope_turnover": "成交額",
        "ziwei_scope_volume": "成交量",
        "ziwei_readiness_title": "本節就緒度",
        "ziwei_readiness_summary": "{ready}/{total} 項有足夠數據；{missing} 項資料不足，其標籤不採信",
        "ziwei_missing_title": "缺數據清單",
        "ziwei_missing_none": "全部項目均有足夠數據。",
        "ziwei_missing_item": "**{name}** — {reason}",
        "ziwei_r_no_flow": "無當日成交資料，A/B/X 無法計算",
        "ziwei_r_no_tech": "無日 K 技術指標（SMA89 / MACD）",
        "ziwei_r_no_tick": "無 LV2 逐筆成交樣本",
        "ziwei_r_low_cover": "逐筆覆蓋率低於 70%，樣本代表性不足",
        "ziwei_r_no_rsi": "RSI14 無法計算（橫盤或資料不足）",
        "ziwei_r_no_doi": "無昨日 OI 快照，ΔOI 熱力不可採信",
        "ziwei_r_no_walls": "無有效 Call / Put 牆位",
        "ziwei_r_partial": "多項上游資料不足，綜合判斷不採信",
        "ziwei_disclaimer": "僅供交叉驗證，非買賣信號；注意確認偏誤。",
        "ziwei_auto_btn": "依數據自動建議",
        "ziwei_clear_btn": "清除標籤",
        "ziwei_auto_note": "8 個檢查項由看板數據規則自動帶入，其餘 4 項（自訂 A–D）保留手標；任何一格都可自行改動。",
        "ziwei_auto_disclaimer": "自動建議由數據規則產生，非命理排盤；僅供自檢與交叉驗證，非買賣信號。",
        "ziwei_posture_title": "數據姿態",
        "ziwei_posture_push": "推 · 多維同向，按既定計劃執行",
        "ziwei_posture_steady": "穩 · 信號混合，維持既有節奏",
        "ziwei_posture_guard": "守 · 風險信號出現，先收斂",
        "ziwei_posture_note": "借用財福線概念，為數據驅動的行為紀律標籤，非命理預測、非買賣信號。",
        "ziwei_table_title": "宮位 × 數據對照",
        "ziwei_table_note": "列出 8 個有數據對應的檢查項、自動建議、依據數值、目前標籤、是否一致，以及就緒狀態與缺數據原因；「一致」欄顯示是否覆寫過建議。",
        "ziwei_col_palace": "宮位",
        "ziwei_col_metric": "數據指標",
        "ziwei_col_value": "數值",
        "ziwei_col_suggest": "自動建議",
        "ziwei_col_current": "目前標籤",
        "ziwei_col_match": "一致",
        "ziwei_match_yes": "是",
        "ziwei_match_no": "否（已改動）",
        "ziwei_m_ming": "三盤共振 / 時段",
        "ziwei_m_wealth": "看漲側佔比 / LC−SP",
        "ziwei_m_career": "收盤 / SMA89 / MACD",
        "ziwei_m_travel": "三盤資金流分歧",
        "ziwei_m_friends": "逐筆覆蓋率",
        "ziwei_m_health": "RSI14 / ΔOI 熱力",
        "ziwei_m_property": "現價距雙牆",
        "ziwei_m_fortune": "同向維數",
        "sidebar_foot": "合約乘數 {mult}；OI 為 T-1 披露。",
        "fetching": "拉取行情與期權鏈…（近月/次月/季月，約 30 秒～3 分鐘，請勿關閉頁面）",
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
- **範圍**：現價左右各 **30 檔**（50 點步長，約 ±1500 點），與券商鏈圖常見 **ATM±20～30 檔** 一致；**僅有 OI 的行權價才畫柱**（圖下會註明有持倉檔數）。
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
        "legend_call_oic": "Call OIC（認購阻力）",
        "legend_put_oic": "Put OIC（認沽支撐）",
        "ai_global_board": "三盤全局",
        "ai_expander": "🤖 全局綜合智能解讀（四維 + 三盤）",
        "ai_disclaimer": "**免責**：以下由大語言模型根據當前看板數據（OIC 存量 / A/B/X 資金流 / ΔOI 熱力 / 技術面擇時 / 三盤共振）生成，僅供學習與情景討論，**不構成投資建議或下單指令**；「操作建議」為假設性情景，請自行止損與合規判斷。",
        "ai_scope_note": "**這是唯一一份全局解讀**，一次生成、適用於近月 / 次月 / 季月三個分頁，不是各盤各看一份。同時讀入：① 三盤各自的 OIC 牆位與共振 ② 三盤各自的 A/B/X 當日成交額方向分佈（真實 LV2 逐筆） ③ 三盤各自 ΔOI 熱力增減倉 ④ RSI14 / SMA89 / MACD 與時段閘門 ⑤ 三盤橫向對照。口徑跟隨上方「成交額 / 成交量」切換。最後給出「操作建議（假設性情景，非下單指令）」。",
        "ai_no_key": "請在 `.streamlit/secrets.toml` 或 Streamlit Cloud Secrets 設定 `DEEPSEEK_API_KEY`（可選 `ENABLE_AI_INSIGHT=true`）。",
        "ai_stale_r": "主動買佔比 **r** 已變更，先前解讀已清除；請重新點 **生成全局智能解讀**（將按新 r 與流向標籤生成）。",
        "ai_btn": "生成全局智能解讀",
        "ai_loading": "智能分析中…",
        "ai_fail": "智能解讀失敗：{err}",
        "ai_empty": "模型未返回內容，請稍後再試。",
        "ai_fallback_local": "大模型未返回正文，已改為 **本地規則解讀**（同樣綜合 OIC / A/B/X / ΔOI / 技術面四維）。請確認 `DEEPSEEK_MODEL = \"deepseek-v4-flash\"`、`DEEPSEEK_BASE_URL = \"https://api.deepseek.com\"`（看板已自動關閉 Flash 思考模式以取得正文）。",
        "ai_fail_fallback": "大模型呼叫失敗，已改為本地規則解讀。原因：{err}",
        "ai_done": "解讀已生成（見下方）",
        "ai_progress_start": "準備請求…",
        "ai_progress_wait": "模型分析中（約 15–60 秒）…",
        "ai_progress_done": "完成",
        "ai_result_title": "全局智能解讀結果（四維 + 三盤）",
        "oic_strike_count": "視窗：現價 ±{per_side} 檔（50 點步長）· 鏈上列出行權價 **{listed}** 檔 · 有持倉（OI>0）**{with_oi}** 檔（每檔最多紅 Call + 綠 Put 各一根柱）",
        "chart_heat_title": "{board} ΔOI 熱力",
        "heatmap_section": "熱力圖",
        "heatmap_oi_fallback": "今日 ΔOI 尚無昨日對照，暫以 **OI** 著色；翌日刷新後顯示 ΔOI 熱力。",
        "heatmap_how_expander": "如何看 ΔOI 熱力圖",
        "heatmap_how_body": """
- **每個格子**：一個行權價 × CALL / PUT 的數值，顏色深淺代表該格數值大小。
- **有昨日 OI 快照時**：以 **ΔOI = 今日 OI − 昨日 OI** 著色，採 **紅–黃–綠** 發散色階；正值是增倉偏綠、負值是減倉偏紅，絕對值越大顏色越深，用來找今日在哪個價位加倉或減倉。
- **尚無昨日快照時**：自動退回以 **OI** 著色（單色黃–橙–紅，越深代表持倉越多），圖下會註明。保存今日 OI 快照、翌日刷新後才會顯示真正的 ΔOI 熱力。
- **與 OIC 牆圖的分工**：OIC 是 `OI × 最新價 × 50` 的**存量金額（港元）**；熱力圖是**合約口數**的增減或存量，單位不同，只作對照、不可相加。
- **視窗**：與 OIC 牆圖一致，現價左右各 **30 檔**（50 點步長），只畫 OI > 0 的行權價。
- **不是買賣信號**：OI 常為 T-1 披露、ΔOI 亦可能全為 0；請配合 A/B/X 資金流、技術面與止損判讀。
""",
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
        "turnover_section": "成交額方向分佈（A/B/X 資金流）",
        "turnover_how_expander": "如何看成交額方向分佈圖",
        "turnover_how_body": """
- **左軸上方（看漲側）**：**LC 買認購** + **SP 賣認沽**；**下方（看跌側）**：**LP 買認沽** + **SC 賣認購**。按行權價每 **200 點** 一檔堆疊。
- **這是「流量」不是「存量」**：用當日 **成交額 / 成交量** 計算，回答「今天資金往哪個價位打」，與上方 OIC（持倉存量）互補；兩者可用作相關性對照，但不能相加。
- **方向來源**：已開通港股期權 LV2 時，逐筆讀取 **A/B/X（主動買 / 主動賣 / 中性）** 真實佔比（按成交額或成交量加權），圖下會標示「真實逐筆」及合約數；個別合約無逐筆樣本時退回 **合約價漲跌 + 側欄 r** 近似。中性盤以 C/P Neutral 顯示。
- **LC-SP / LP-SC 對照表**：每檔的 **LC−SP** 與 **LP−SC** 淨額；括號表示負值。正數越大代表該側主導越強。
- **非買賣信號**：只描述成交結構，請配合 OIC 牆、技術面與止損。
""",
        "turnover_metric": "統計口徑",
        "turnover_value_turnover": "成交額（港元）",
        "turnover_value_volume": "成交量（張）",
        "turnover_chart_title": "{board} 成交額方向分佈 · 每檔 {step} 點",
        "turnover_caption": "看漲側（LC+SP）{bull} · 看跌側（LP+SC）{bear} · 中性 {neutral}",
        "turnover_net_title": "LC−SP vs LP−SC 淨額對照（按行權價）",
        "turnover_col_lc_sp": "LC−SP 淨額",
        "turnover_col_lp_sc": "LP−SC 淨額",
        "turnover_empty": "此盤無成交數據。",
        "turnover_axis_turnover": "成交額（港元）",
        "turnover_axis_volume": "成交量（張）",
        "turnover_lc": "LC 買認購",
        "turnover_sp": "SP 賣認沽",
        "turnover_lp": "LP 買認沽",
        "turnover_sc": "SC 賣認購",
        "turnover_cn": "C 中性",
        "turnover_pn": "P 中性",
        "turnover_proxy_note": "A/B/X 只反映當日成交額 / 成交量（非持倉、非平倉合約），只可與 OIC 存量作相關性對照，不可相加。逐筆最多取最近 1000 筆；無樣本合約以合約價漲跌 + 主動買佔比 r 近似。",
        "turnover_source_tick": "方向來源：**真實逐筆 A/B/X**（LV2）— 本盤 {real}/{total} 個合約有逐筆樣本，共 {sample:,} 筆。",
        "turnover_source_proxy": "方向來源：**近似**（合約價漲跌 + 主動買佔比 r）— 本盤無可用逐筆樣本。",
        "export_button": "下載 Excel（三盤完整數據）",
        "export_caption": "滙出三盤的資金流、淨額對照、合約明細與合約級 A/B/X + C Com 表（多工作表 .xlsx）。",
        "export_sheet_overview": "概覽",
        "export_col_item": "項目",
        "export_col_value": "數值",
        "export_item_generated": "擷取時間",
        "export_item_endpoint": "數據源",
        "export_item_source": "方向來源",
        "export_item_resonance": "共振",
        "export_item_walls": "{board} 牆位",
        "abx_section": "合約級 A/B/X 明細",
        "abx_how": "逐個合約列出 **A 主動買 % / B 主動賣 % / X 中性 %** 與 **C Com 方向標籤**：CALL 的 A 主導記 LC、B 主導記 SC；PUT 的 A 主導記 LP、B 主導記 SP；數字為主導佔比取整（如 LC83、SC100）。N 為真實逐筆樣本筆數（近似模式則為成交量）。",
        "abx_call_block": "認購 CALL",
        "abx_put_block": "認沽 PUT",
        "abx_empty": "本盤暫無有成交的合約。",
        "abx_col_code": "合約代碼",
        "abx_col_n": "N 筆數",
        "abx_col_a": "A 主動買 %",
        "abx_col_b": "B 主動賣 %",
        "abx_col_x": "X 中性 %",
        "abx_col_com": "C Com",
        "abx_col_turnover": "成交額",
        "abx_col_volume": "成交量",
        "abx_col_source": "來源",
        "abx_legend": "C Com 配色（Excel）：LC / SP 看漲側橙色；LP / SC 看跌側藍色；NEUTRAL 灰色。A+B+X 恆為 100%，口徑跟隨上方「成交額 / 成交量」切換。",
        "login_title": "登入 · 恆指期權月度策略看板",
        "login_hint": "本看板僅供授權使用者，請輸入帳號與密碼。",
        "login_username": "帳號",
        "login_password": "密碼",
        "login_remember": "記住我（12 小時）",
        "login_submit": "登入",
        "login_failed": "帳號或密碼錯誤，或帳號已停用。",
        "login_locked": "嘗試次數過多，請於 {seconds} 秒後再試。",
        "login_no_admin": "尚未建立管理員帳號；請在伺服器執行 scripts/init_admin.py。",
        "login_file_corrupt": "使用者資料檔無法讀取，已拒絕登入以保護系統；請檢查伺服器上的 data/users.json。",
        "login_footer": "帳號資料存放於本機伺服器，密碼以 PBKDF2 雜湊保存；請勿在公用電腦勾選「記住我」。",
        "admin_panel_title": "管理員設定",
        "admin_signed_in": "已登入：{user}（{role}）",
        "admin_last_login": "上次登入：{ts}",
        "role_admin": "管理員",
        "role_viewer": "檢視者",
        "admin_change_pw": "修改密碼",
        "admin_old_pw": "目前密碼",
        "admin_new_pw": "新密碼（至少 8 位）",
        "admin_new_pw_confirm": "確認新密碼",
        "admin_save_pw": "更新密碼",
        "admin_pw_saved": "密碼已更新；其他裝置的舊登入已失效。",
        "admin_pw_mismatch": "兩次輸入的新密碼不一致。",
        "admin_user_mgmt": "使用者管理",
        "admin_add_user": "新增使用者（管理員手動建立）",
        "admin_new_username": "新帳號",
        "admin_new_user_pw": "初始密碼",
        "admin_new_user_role": "角色",
        "admin_add_submit": "建立帳號",
        "admin_add_done": "已建立 {user}",
        "admin_no_self_signup": "不提供公開註冊；僅管理員可於此新增帳號。",
        "admin_logout": "登出",
        "admin_security_note": "密碼與工作階段 token 不寫入程式碼或 Git；建議透過 HTTPS 存取。",
        "admin_err_bad_username": "帳號需為 3–64 位英數字或 _-.@",
        "admin_err_short_password": "密碼至少 8 位。",
        "admin_err_bad_role": "角色無效。",
        "admin_err_exists": "帳號已存在。",
        "admin_err_wrong_old_password": "目前密碼不正確。",
        "admin_err_no_user": "找不到使用者。",
        "admin_err_users_file_corrupt": "使用者資料檔損毀。",
        "acct_user": "使用者",
        "acct_guest": "訪客",
        "acct_remaining": "剩餘 {n} 次",
        "acct_pro": "專業版 · 無限次",
        "acct_upgrade": "升級到專業版",
        "acct_manage": "管理訂閱",
        "acct_contact": "聯絡：Techlife2027@gmail.com",
        "acct_ai_disclaimer": "AI 生成內容可能有誤",
        "acct_dialog_title": "帳戶",
        "acct_login_required": "升級前請先登入或註冊；看板內容無需登入即可瀏覽。",
        "acct_mode": "",
        "acct_login_tab": "登入",
        "acct_register_tab": "註冊",
        "acct_email": "電郵",
        "acct_password": "密碼",
        "acct_confirm": "確認密碼",
        "acct_submit_login": "登入",
        "acct_submit_register": "建立帳號",
        "acct_err_mismatch": "兩次密碼不一致。",
        "acct_err_bad_email": "請輸入有效的電郵地址。",
        "acct_err_short_password": "密碼至少 8 位。",
        "acct_err_exists": "此電郵已註冊，請直接登入。",
        "acct_err_invalid": "電郵或密碼不正確。",
        "acct_error_generic": "暫時無法完成，請稍後再試。",
        "acct_quota_end": "可用次數已用盡，請升級到專業版後繼續。",
        "acct_plan_title": "選擇方案",
        "acct_plan_pick": "方案",
        "acct_plan_monthly": "月費 HK$88",
        "acct_plan_quarterly": "季費 HK$198",
        "acct_plan_yearly": "年費 HK$688",
        "acct_checkout_cta": "前往付款",
        "acct_checkout_hint": "點選後直接前往 Stripe 付款頁（新分頁開啟）。付款完成後，按 Stripe 頁面上的綠色按鈕即可立即返回，無須等候自動跳轉；本頁會自動升級為專業版。",
        "acct_checkout_retry": "重試",
        "acct_checkout_open": "開啟付款頁",
        "acct_portal_open": "開啟管理頁",
        "acct_login_btn": "登入",
        "acct_logout_btn": "登出",
        # Administrator console (gear → sign-in → user management)
        "adm_gear_help": "管理員入口",
        "adm_login_title": "管理員登入",
        "adm_login_hint": "請輸入管理員帳號與密碼；看板內容仍維持免登入公開瀏覽。",
        "adm_not_configured": "尚未設定管理員憑據（伺服器環境變數），管理後台已停用。",
        "adm_username": "管理員帳號",
        "adm_password": "管理員密碼",
        "adm_login_btn": "登入管理後台",
        "adm_back": "返回看板",
        "adm_login_locked": "嘗試次數過多，請於 {seconds} 秒後再試。",
        "adm_login_failed": "帳號或密碼錯誤。請留意大小寫、全形／半形符號（$ 與 ￥、＄），並確認密碼前後沒有多留空格。",
        "adm_security_note": "管理員憑據與工作階段 token 不寫入程式碼或 Git；請透過 HTTPS 存取。",
        "adm_panel_title": "使用者管理",
        "adm_signed_in": "管理員：{user}",
        "adm_logout": "登出管理後台",
        "adm_total_users": "共 {n} 位使用者",
        "adm_no_users": "目前沒有使用者帳號。",
        "adm_col_email": "電郵",
        "adm_col_tier": "方案",
        "adm_col_status": "狀態",
        "adm_col_used": "已用次數",
        "adm_col_remaining": "剩餘次數",
        "adm_col_login_count": "登入次數",
        "adm_col_created": "建立時間",
        "adm_col_last_login": "最後登入",
        "adm_tier_free": "免費版",
        "adm_tier_pro": "專業版",
        "adm_status_active": "啟用",
        "adm_status_disabled": "停用",
        "adm_unlimited": "無限",
        "adm_add_title": "新增使用者",
        "adm_add_email": "電郵地址",
        "adm_add_password": "初始密碼（預設 1234567）",
        "adm_add_tier": "方案",
        "adm_add_submit": "建立使用者",
        "adm_add_ok": "已建立 {email}；初始密碼：{password}",
        "adm_add_err_exists": "此電郵已存在。",
        "adm_add_err_email": "請輸入有效的電郵地址。",
        "adm_add_err_pw": "密碼至少 6 位。",
        "adm_manage_title": "管理選定使用者",
        "adm_select_user": "選擇使用者",
        "adm_recent_logins": "最後 5 次登入時間",
        "adm_no_logins": "尚無登入紀錄",
        "adm_set_pro": "設為專業版",
        "adm_set_free": "設為免費版",
        "adm_disable": "停用帳號",
        "adm_enable": "啟用帳號",
        "adm_reset_usage": "重置已用次數",
        "adm_new_pw": "重設密碼（預設 1234567）",
        "adm_reset_pw_btn": "更新密碼",
        "adm_reset_pw_ok": "密碼已更新為：{password}；該使用者的舊登入已失效。",
        "adm_op_ok": "已更新 {email}",
        "adm_op_fail": "操作失敗，請稍後再試。",
        "adm_delete_warn": "刪除只移除本地帳號、用量與登入紀錄，不會取消 Stripe 訂閱。",
        "adm_delete_confirm": "我確認刪除此使用者及其本地紀錄",
        "adm_delete": "刪除使用者",
        "adm_delete_ok": "已刪除 {email}",
        "adm_guests_title": "訪客記錄（未登入）",
        "adm_total_guests": "共 {n} 位訪客",
        "adm_no_guests": "目前沒有訪客使用紀錄。",
        "adm_col_guest_id": "訪客編號",
        "adm_col_first_seen": "首次使用",
        "adm_col_last_seen": "最近使用",
        "adm_col_manual_refresh": "手動刷新",
        "adm_col_excel_export": "Excel 匯出",
        "adm_col_ai_insight": "AI 解讀",
        "adm_guests_note": "訪客以瀏覽器 cookie 識別；更換瀏覽器或清除 cookie 會視為新訪客。",
        "tab_live": "即時看板",
        "sim_tab": "模擬盤與回測",
        "nav_title": "功能頁面（點按切換）",
        "nav_hint": "藍色實心＝目前所在頁；白底藍框＝其他可切換頁面，點一下即可前往。回測與即時模擬盤為會員功能。",
        "sim_title": "回測",
        "sim_members_only": "回測與即時模擬盤僅供註冊用戶使用；訪客請先登入或註冊帳號。",
        "sim_login_btn": "登入 / 註冊",
        "sim_signed_in": "已登入：{email}",
        "sim_data_title": "歷史期權鏈數據",
        "sim_data_summary": "已入庫 {days} 個交易日、{rows} 列合約數據（{first} 至 {last}）。",
        "sim_data_empty": "歷史數據載入中，請稍後再試。",
        "sim_window_title": "選擇回測時段",
        "sim_window_hint": "規則集與回測共用同一套事件回放引擎；成交統一在訊號次日執行，避免未來函數。",
        "sim_disclaimer": "本頁為模擬與研究用途，不構成投資建議；AI 生成內容可能有誤。",
        "sim_rules_title": "規則集",
        "sim_rules_select": "選擇規則集",
        "sim_rules_new": "新增規則集",
        "sim_rules_new_name": "新規則集名稱",
        "sim_rules_copy": "複製",
        "sim_rules_delete": "刪除",
        "sim_rules_save": "儲存規則",
        "sim_rules_saved": "已儲存規則集 {name}",
        "sim_rules_preset": "套用範本",
        "sim_rules_apply": "套用",
        "sim_rules_none": "尚無規則集，請先新增或套用範本。",
        "sim_editor_title": "規則編輯器",
        "sim_editor_hint": "交易所硬規格（每點 HK$50、最小波幅 1 點、歐式行權、HK$10.54/邊/張）不可修改。",
        "sim_group_selection": "① 選合約",
        "sim_group_entry": "② 入場訊號",
        "sim_group_order": "③ 下單結構",
        "sim_group_exit": "④ 出場",
        "sim_group_cost": "⑤ 執行成本",
        "sim_group_risk": "⑥ 資金與風控",
        "sim_group_session": "⑦ 時段",
        "sim_capital": "初始資金 (HK$)",
        "sim_field_expiries": "到期月（可多選）",
        "sim_exp_near": "近月", "sim_exp_next": "次月", "sim_exp_quarter": "季月",
        "sim_field_strikes_around_atm": "ATM 附近檔數",
        "sim_field_min_oi": "最小未平倉量",
        "sim_field_min_volume": "最小成交量",
        "sim_field_min_premium": "最小權利金 (點)",
        "sim_field_max_days_to_expiry": "最長距到期交易日",
        "sim_field_exit_before_expiry_days": "到期前 N 交易日平倉",
        "sim_field_signals": "入場訊號（可多選）",
        "sim_sig_oi_change": "未平倉量變動", "sim_sig_volume_surge": "成交量放大",
        "sim_sig_wall_break": "Call/Put 牆突破", "sim_sig_always": "每日（不限訊號）",
        "sim_field_signal_mode": "訊號組合",
        "sim_mode_any": "任一成立", "sim_mode_all": "全部成立",
        "sim_field_oi_change_min": "OI 變動門檻",
        "sim_field_volume_surge_multiple": "成交量放大倍數",
        "sim_field_wall_break_points": "破牆點數",
        "sim_field_direction": "方向",
        "sim_dir_auto": "自動（動能）", "sim_dir_call": "只做看漲", "sim_dir_put": "只做看跌",
        "sim_field_momentum_lookback": "動能回看天數",
        "sim_field_cooldown_days": "入場冷卻天數",
        "sim_field_max_entries_per_day": "每日最多入場",
        "sim_field_structure": "下單結構",
        "sim_struct_long_call": "買入認購 (Long Call)", "sim_struct_long_put": "買入認沽 (Long Put)",
        "sim_struct_short_call": "賣出認購 (Short Call)", "sim_struct_short_put": "賣出認沽 (Short Put)",
        "sim_struct_bull_call_spread": "牛市認購價差", "sim_struct_bear_put_spread": "熊市認沽價差",
        "sim_field_lots": "張數",
        "sim_field_spread_width_strikes": "價差寬度（檔）",
        "sim_field_strike_offset": "行使價偏移（檔）",
        "sim_field_take_profit_pct": "止盈 (%)",
        "sim_field_stop_loss_pct": "止損 (%)",
        "sim_field_max_hold_days": "最長持有交易日",
        "sim_field_commission_per_side": "佣金 (HK$/邊/張)",
        "sim_field_exchange_fee": "交易所費 + 證監會徵費（固定 HK$10.54）",
        "sim_field_slippage_ticks": "滑點（最小波幅）",
        "sim_field_spread_points": "假定買賣價差 (點)",
        "sim_field_fill": "成交價來源",
        "sim_fill_oqp": "官方報價 O.Q.P.", "sim_fill_mid": "日內高低中價",
        "sim_fill_auto": "優先 Futu 真實買賣價",
        "sim_field_max_positions": "最大同時持倉",
        "sim_field_max_premium_pct": "單筆權利金上限 (%)",
        "sim_field_max_margin_pct": "空頭曝險上限 (%)",
        "sim_field_daily_loss_limit": "單日虧損上限 (HK$)",
        "sim_field_entry_on_expiry_week": "允許到期週入場",
        "sim_range_preset": "時段快捷",
        "sim_range_all": "全部", "sim_range_3m": "近 3 個月", "sim_range_6m": "近 6 個月",
        "sim_range_1y": "近 1 年", "sim_range_custom": "自訂",
        "sim_start": "起始交易日", "sim_end": "結束交易日",
        "sim_walk": "滑動窗口驗證", "sim_walk_windows": "窗口數",
        "sim_run": "執行回測", "sim_running": "事件回放中…",
        "sim_result_title": "回測結果",
        "sim_warn_title": "假設與限制",
        "sim_no_trades": "沒有成交；請放寬訊號或選合約條件。",
        "sim_trades_title": "交易明細",
        "sim_error": "回測失敗：{error}",
        "sim_metric_end_equity": "期末淨值", "sim_metric_total_return_pct": "總報酬",
        "sim_metric_annualized_pct": "年化", "sim_metric_max_drawdown_pct": "最大回撤",
        "sim_metric_sharpe": "夏普", "sim_metric_trades": "交易數",
        "sim_metric_win_rate_pct": "勝率", "sim_metric_fees_total": "總費用",
        "sim_futu_title": "Futu 收盤快照",
        "sim_futu_summary": "已收錄 {days} 天、{rows} 列合約，其中 {quoted} 列有真實買賣價。",
        "sim_futu_empty": "尚未收錄；每日 16:45 自動抓取。",
        "sim_walk_title": "滑動窗口結果",
        "sim_walk_hint": "把所選時段等分成 N 段，各段獨立回測一次（規則參數不變），比較每段績效是否穩定；用來檢查策略是否只適用於某一段行情、是否過度擬合。",
        # --- three-way navigation + backtest quota -------------------------
        "tab_backtest": "回測",
        "tab_paper": "即時模擬盤",
        "sim_quota_left": "剩餘可用次數：{n}（每次執行回測扣 1 次）",
        "sim_quota_unlimited": "專業版：回測次數不限",
        "sim_quota_disabled": "可用次數已用完，請升級後再執行回測。",
        "sim_charge_note": "執行回測將扣 1 次使用額度。",
        "adm_col_backtest": "回測",
        # --- ① A/B/X real-time indicator cards -----------------------------
        "abx_metrics_title": "A/B/X 當日資金流指標",
        "abx_metric_a": "A 主動買 %",
        "abx_metric_b": "B 主動賣 %",
        "abx_metric_x": "X 中性 %",
        "abx_metric_net": "看漲側淨額 (HK$)",
        "abx_metric_strength": "方向強度 A/(A+B)",
        "abx_metrics_caption": "共識合約 **{com}** · Top3 行使價集中度 {top3:.1f}% · 看漲/看跌比 {ratio} · 逐筆覆蓋 {real}/{total} · {source}",
        "abx_metrics_hint": "A/B/X 只描述當日成交流向，不代表未平倉量；無逐筆樣本時以價格變動與 r 近似。",
        "abx_source_tick": "真實逐筆",
        "abx_source_proxy": "近似值",
        "abx_metric_none": "—",
        # --- ② snapshot coverage shown on the backtest page ----------------
        "sim_abx_title": "A/B/X 日快照",
        "sim_abx_summary": "已收錄 {days} 天、{rows} 列合約層 A/B/X，共 {ticks} 筆逐筆。",
        "sim_abx_empty": "尚未收錄；每日 16:50 自動抓取。",
        "sim_intraday_title": "5 分鐘鏈快照",
        "sim_intraday_summary": "已收錄 {bars} 個時點、{rows} 列合約（{first} 至 {last}），保留最近 6 個月。",
        "sim_intraday_empty": "尚未收錄；交易時段每 5 分鐘自動抓取。",
        # --- live paper-trading simulator ----------------------------------
        "paper_title": "即時模擬盤",
        "paper_members_only": "即時模擬盤僅供註冊用戶使用；訪客請先登入或註冊帳號。",
        "paper_hint": "啟用後由伺服器每 5 分鐘依規則自動執行，不需保持瀏覽器開啟；不會下達真實訂單。",
        "paper_status_running": "運行中",
        "paper_status_stopped": "已停止",
        "paper_status_none": "尚未啟用",
        "paper_col_started": "啟用時間", "paper_col_last": "最近執行",
        "paper_col_cash": "現金 (HK$)", "paper_col_equity": "淨值 (HK$)",
        "paper_col_pnl": "累計損益 (HK$)", "paper_col_positions": "持倉數",
        "paper_ruleset": "使用規則集（與「回測」頁同步）", "paper_no_rules": "請先在「回測」頁新增或套用規則集。",
        "paper_rules_title": "即時模擬盤規則（沿用回測所選，可修改）",
        "paper_rules_hint": "規則集與編輯器數值沿用「回測」頁目前的選擇；可直接在此修改，啟用時以畫面上的參數為準。",
        "paper_rules_locked": "運行中：規則集名稱固定在「{name}」；下方參數仍可修改並按「套用修改」，下次 5 分鐘執行起生效。",
        "paper_apply": "套用修改至運行中的模擬盤",
        "paper_applied": "已套用修改；下一次 5 分鐘執行起生效，既有持倉與損益不會清除。",
        "paper_start": "啟用即時模擬盤", "paper_stop": "停止", "paper_reset": "重置帳戶",
        "paper_started": "已啟用；伺服器將於交易時段每 5 分鐘執行一次。",
        "paper_stopped": "已停止。", "paper_reset_done": "已重置帳戶。",
        "paper_positions_title": "目前持倉", "paper_events_title": "執行日誌",
        "paper_empty": "暫無資料",
        "paper_data_title": "即時資料覆蓋",
        "paper_data_summary": "已收錄 {bars} 個 5 分鐘快照、{rows} 列合約；最近 {last}。",
        "paper_data_empty": "尚未收錄 5 分鐘快照；交易時段每 5 分鐘自動抓取。",
        "paper_col_time": "時間", "paper_col_kind": "事件", "paper_col_detail": "內容",
        "paper_col_pnl_col": "損益", "paper_col_equity_col": "淨值",
        "paper_col_expiry": "到期月", "paper_col_strike": "行使價", "paper_col_cp": "C/P",
        "paper_col_qty": "方向", "paper_col_lots": "張數", "paper_col_entry": "進場點數",
        "paper_col_structure": "結構", "paper_col_opened": "進場時間",
        "paper_disclaimer": "本頁為模擬與研究用途，不構成投資建議；AI 生成內容可能有誤。",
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

**4b. Turnover direction (flow)**

Each board also shows **turnover / volume by strike (200-pt buckets)** as diverging bars: **LC+SP bullish (up) / LP+SC bearish (down)**. It splits today's trades with A/B/X (aggressive buy/sell/neutral) — "where money went today". **Complements OIC stock; never add them.** HK option LV2 is enabled, so real tick A/B/X shares are used; contracts without a tick sample fall back to price change + r proxy.

**5. Technicals & Zi Wei**

Daily RSI, SMA89; **9:15–9:30** HK open: observe only. Zi Wei notes are manual cross-check, not signals.

**6. Limits**

Lagged OI, no ticks; use your own risk controls.
""",
        "sidebar_conn": "Connection",
        "opend_host": "OpenD Host",
        "opend_port": "OpenD Port",
        "buy_ratio": "Active-buy ratio r (if no ticks)",
        "buy_ratio_hint": "Moving r updates table flow tags and bull ratio instantly; at 50% uses ΔOI+price tags.",
        "buy_ratio_state_full": "Tick coverage **{total}/{total}**: every contract has real A/B/X, so this control is disabled (r has no effect).",
        "buy_ratio_state_partial": "Tick coverage **{real}/{total}**: r only drives the A/B/X proxy for **{missing} contracts without ticks**.",
        "buy_ratio_state_none": "No tick samples (0/{total}): all A/B/X are proxied and r is the only direction source.",
        "buy_ratio_state_empty": "No data loaded yet; click Refresh data to show tick coverage.",
        "buy_ratio_legacy_note": "Note: r also drives Flow tags and the bull ratio — legacy ΔOI-based metrics with a different basis from A/B/X.",
        "save_snap": "Save today’s OI snapshot after refresh",
        "ziwei_header": "Zi Wei · twelve palaces",
        "ziwei_placeholder": "e.g. 12/5 strike 22000 LP watch",
        "ziwei_help": "Memo (date ↔ strike ↔ action)",
        "ziwei_how_expander": "Zi Wei with options",
        "ziwei_how_body": """
**Zi Wei in brief**

Twelve palaces, luck cycles, daily layers, and four mutations (Lu/Quan/Ke/Ji) frame **timing**. Birth data is required for a real chart; **this app does not auto-chart** — only **manual tags** on a fixed layout (center = daily / mutations note).

**Naming**

The data-oriented **new name comes first**; the original palace name is shown in small type in parentheses, e.g. "Flow (old: Wealth)". Sidebar cells are narrow, so the new name sits on top with the old name in smaller type below. The 4 palaces with no data counterpart are labelled "Custom A-D" and stay manual.

**Palaces ↔ options (cross-check)**

| New name | Old palace | Data used |
|----------|-----------|-----------|
| **Session** | Life | Tri-board resonance / 9:30 gate |
| **Flow** | Wealth | Bullish share / LC-SP net |
| **Trend** | Career | Close / SMA89 / MACD |
| **Board spread** | Travel | Tri-board flow divergence |
| **Data quality** | Friends | LV2 tick coverage |
| **Volatility** | Health | RSI14 / dOI heatmap |
| **Range** | Property | Distance to walls |
| **Consensus** | Fortune | Aligned dimensions |
| **Custom A-D** | Siblings / Spouse / Children / Parents | No data counterpart, manual |

With **Call/Put walls & OI resonance**: technical long + Flow/Trend/Board spread "good" → slightly higher conviction; Volatility "bad" or conflict → wait. Stops stay price-based.

**Layout**

Sidebar shows a **sample face (Life at noon slot)**; your real chart rotates — tag by palace name for today.
""",
        "ziwei_face_caption": "Twelve palaces (new name first, original in small type; center = daily note)",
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
        "palace_new_ming": "Session",
        "palace_new_siblings": "Custom A",
        "palace_new_spouse": "Custom B",
        "palace_new_children": "Custom C",
        "palace_new_wealth": "Flow",
        "palace_new_health": "Volatility",
        "palace_new_travel": "Board spread",
        "palace_new_friends": "Data quality",
        "palace_new_career": "Trend",
        "palace_new_property": "Range",
        "palace_new_fortune": "Consensus",
        "palace_new_parents": "Custom D",
        "ziwei_name_full": "{new} (old: {old})",
        "ziwei_name_hint": "New name first; the original palace name is shown in small type.",
        "ziwei_col_ready": "Ready",
        "ziwei_col_reason": "Missing data",
        "ziwei_ready_yes": "Yes",
        "ziwei_ready_no": "No",
        "ziwei_col_generated": "Generated (HK)",
        "ziwei_col_scope": "Basis",
        "ziwei_scope_turnover": "Turnover",
        "ziwei_scope_volume": "Volume",
        "ziwei_readiness_title": "Data readiness",
        "ziwei_readiness_summary": "{ready}/{total} items have sufficient data; {missing} item(s) lack data and their tags are not trusted",
        "ziwei_missing_title": "Missing data",
        "ziwei_missing_none": "All items have sufficient data.",
        "ziwei_missing_item": "**{name}** - {reason}",
        "ziwei_r_no_flow": "No same-day turnover; A/B/X cannot be computed",
        "ziwei_r_no_tech": "No daily technicals (SMA89 / MACD)",
        "ziwei_r_no_tick": "No LV2 tick samples",
        "ziwei_r_low_cover": "Tick coverage below 70%; sample not representative",
        "ziwei_r_no_rsi": "RSI14 unavailable (flat or insufficient data)",
        "ziwei_r_no_doi": "No yesterday OI snapshot; dOI heatmap not trusted",
        "ziwei_r_no_walls": "No valid Call / Put walls",
        "ziwei_r_partial": "Too many upstream gaps; consensus not trusted",
        "ziwei_disclaimer": "Cross-check only, not trade signals.",
        "ziwei_auto_btn": "Auto-suggest",
        "ziwei_clear_btn": "Clear tags",
        "ziwei_auto_note": "8 check items are filled from dashboard data rules; the other 4 (Custom A-D) stay manual. Every tag can be overridden.",
        "ziwei_auto_disclaimer": "Suggestions come from data rules, not chart casting. Self-check only, not trade signals.",
        "ziwei_posture_title": "Data posture",
        "ziwei_posture_push": "Push - dimensions align, follow the plan",
        "ziwei_posture_steady": "Steady - mixed signals, keep the pace",
        "ziwei_posture_guard": "Guard - risk signal present, scale back",
        "ziwei_posture_note": "Borrows the push / steady / guard wording as a data-driven discipline label, not a forecast or trade signal.",
        "ziwei_table_title": "Palace x data cross-check",
        "ziwei_table_note": "The 8 items with a data counterpart, their suggested tag, evidence, current tag, match flag, readiness and missing-data reason; Match shows overrides.",
        "ziwei_col_palace": "Palace",
        "ziwei_col_metric": "Metric",
        "ziwei_col_value": "Value",
        "ziwei_col_suggest": "Suggested",
        "ziwei_col_current": "Current",
        "ziwei_col_match": "Match",
        "ziwei_match_yes": "Yes",
        "ziwei_match_no": "No (edited)",
        "ziwei_m_ming": "Resonance / session",
        "ziwei_m_wealth": "Bullish share / LC-SP",
        "ziwei_m_career": "Close / SMA89 / MACD",
        "ziwei_m_travel": "Tri-board flow spread",
        "ziwei_m_friends": "Tick coverage",
        "ziwei_m_health": "RSI14 / dOI heatmap",
        "ziwei_m_property": "Distance to walls",
        "ziwei_m_fortune": "Aligned dimensions",
        "sidebar_foot": "Contract multiplier {mult}; OI is T-1.",
        "fetching": "Loading OpenD data (3 boards; may take 30s–3min)…",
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
- **Window**: ~**28 strikes** each side of ATM (~±1400 pts at 50-pt steps), typical for chain OI profiles; empty strikes show as grid gaps only.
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
        "legend_call_oic": "Call OIC (resistance)",
        "legend_put_oic": "Put OIC (support)",
        "ai_global_board": "All three boards",
        "ai_expander": "🤖 Global AI read (4 dimensions + 3 boards)",
        "ai_disclaimer": "**Disclaimer**: LLM output from dashboard data (OIC stock / A/B/X flow / ΔOI heatmap / technicals / tri-board resonance); **not investment advice or orders**. Action ideas are hypothetical scenarios. Use your own stops and compliance checks.",
        "ai_scope_note": "**This is ONE global read**: generated once and shared by the near / next / quarter tabs, not one read per board. It combines: (1) OIC walls & resonance per board (2) A/B/X turnover direction from real LV2 ticks per board (3) ΔOI heatmap per board (4) RSI14 / SMA89 / MACD & session gate (5) cross-board comparison. Follows the turnover / volume selector above. Ends with action ideas (hypothetical, not orders).",
        "ai_no_key": "Set `DEEPSEEK_API_KEY` in `.streamlit/secrets.toml` or Streamlit Cloud Secrets (`ENABLE_AI_INSIGHT=true` optional).",
        "ai_stale_r": "**Active-buy ratio r** changed; previous insight was cleared. Click **Generate global AI read** again to use the new r and flow tags.",
        "ai_btn": "Generate global AI read",
        "ai_loading": "Analyzing…",
        "ai_fail": "AI insight failed: {err}",
        "ai_empty": "Empty model response. Try again.",
        "ai_fallback_local": "LLM returned no text; showing **rule-based read**. Use `DEEPSEEK_MODEL=deepseek-v4-flash` and base `https://api.deepseek.com` (thinking mode is disabled for insights).",
        "ai_fail_fallback": "LLM call failed; rule-based read shown. Reason: {err}",
        "ai_done": "Insight ready below.",
        "ai_progress_start": "Preparing request…",
        "ai_progress_wait": "Analyzing (often 15–60s)…",
        "ai_progress_done": "Done",
        "ai_result_title": "Global AI read (4 dimensions + 3 boards)",
        "oic_strike_count": "Window: spot ±{per_side} strikes · **{listed}** listed · **{with_oi}** with OI>0 (up to one Call + one Put bar per strike)",
        "chart_heat_title": "{board} ΔOI heatmap",
        "heatmap_section": "Heatmap",
        "heatmap_oi_fallback": "No yesterday ΔOI yet — showing **OI** (orange); refresh tomorrow for ΔOI colors.",
        "heatmap_how_expander": "How to read the ΔOI heatmap",
        "heatmap_how_body": """
- **Each cell**: one strike × CALL / PUT value; colour intensity encodes its magnitude.
- **With a yesterday OI snapshot**: coloured by **ΔOI = today OI − yesterday OI** on a **red–yellow–green** diverging scale. Positive (added positions) leans green, negative (reduced) leans red; the larger the absolute value, the stronger the colour — use it to see where contracts were added or cut today.
- **Without a snapshot**: automatically falls back to **OI** (a single yellow–orange–red scale, darker = more open interest) and a note appears below the chart. Save today's OI snapshot and refresh on the next trading day for real ΔOI colours.
- **Versus the OIC wall chart**: OIC is a **stock value** (`OI × last × 50`, HKD); the heatmap is a **contract count** (change or stock). Different units — correlate, never add.
- **Window**: same as the OIC chart, ±**30 strikes** around spot (50-pt steps); only strikes with OI > 0 are drawn.
- **Not a signal**: OI is often T-1 and ΔOI may be all zero; combine with A/B/X flow, technicals and stops.
""",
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
        "turnover_section": "Turnover direction distribution (A/B/X flow)",
        "turnover_how_expander": "How to read the turnover distribution",
        "turnover_how_body": """
- **Above zero (bullish)**: **LC long call** + **SP short put**; **below zero (bearish)**: **LP long put** + **SC short call**. Stacked in **200-point** strike buckets.
- **Flow, not stock**: built from today's **turnover / volume** — answers "where did money go today". Complements the OIC chart above (stock/positioning); use them for correlation, never add them together.
- **Direction source**: with HK option **LV2** on OpenD, real tick **A/B/X** (aggressive buy / sell / neutral) shares are used (weighted by turnover or volume); a badge below the chart shows the "real tick" source and contract count. Contracts without a tick sample fall back to **contract price change + sidebar r** proxy. Neutral ticks show as C/P Neutral.
- **LC-SP / LP-SC table**: per-bucket **LC−SP** and **LP−SC** net values; parentheses mean negative. Larger magnitude = stronger dominance on that side.
- **Not a signal**: describes trade structure only; combine with OIC walls, technicals and stops.
""",
        "turnover_metric": "Metric",
        "turnover_value_turnover": "Turnover (HKD)",
        "turnover_value_volume": "Volume (contracts)",
        "turnover_chart_title": "{board} turnover direction · {step}-pt buckets",
        "turnover_caption": "Bullish (LC+SP) {bull} · Bearish (LP+SC) {bear} · Neutral {neutral}",
        "turnover_net_title": "LC−SP vs LP−SC net by strike",
        "turnover_col_lc_sp": "LC−SP net",
        "turnover_col_lp_sc": "LP−SC net",
        "turnover_empty": "No turnover data for this board.",
        "turnover_axis_turnover": "Turnover (HKD)",
        "turnover_axis_volume": "Volume (contracts)",
        "turnover_lc": "LC long call",
        "turnover_sp": "SP short put",
        "turnover_lp": "LP long put",
        "turnover_sc": "SC short call",
        "turnover_cn": "Call neutral",
        "turnover_pn": "Put neutral",
        "turnover_proxy_note": "A/B/X reflects today's turnover / volume only (not open interest, not closing trades) — correlate with OIC stock, never add them. Up to the latest 1000 ticks are used; contracts without a sample fall back to contract price change + active-buy ratio r.",
        "turnover_source_tick": "Direction source: **real tick A/B/X** (LV2) — {real}/{total} contracts in this board have tick samples, {sample:,} ticks in total.",
        "turnover_source_proxy": "Direction source: **proxy** (contract price change + active-buy ratio r) — no usable tick sample for this board.",
        "export_button": "Download Excel (all 3 boards)",
        "export_caption": "Export A/B/X flow, net comparison, contract detail and the contract-level C Com sheet for all boards (multi-sheet .xlsx).",
        "export_sheet_overview": "Overview",
        "export_col_item": "Item",
        "export_col_value": "Value",
        "export_item_generated": "Fetched at",
        "export_item_endpoint": "Data source",
        "export_item_source": "Direction source",
        "export_item_resonance": "Resonance",
        "export_item_walls": "{board} walls",
        "abx_section": "Contract-level A/B/X detail",
        "abx_how": "One row per contract with **A aggressive BUY % / B aggressive SELL % / X neutral %** and the **C Com direction label**: for CALL, A-dominant becomes LC and B-dominant becomes SC; for PUT, A-dominant becomes LP and B-dominant becomes SP. The number is the dominant share rounded (LC83, SC100). N is the real tick sample count (volume in proxy mode).",
        "abx_call_block": "CALL",
        "abx_put_block": "PUT",
        "abx_empty": "No contracts with trades in this board.",
        "abx_col_code": "Code",
        "abx_col_n": "N ticks",
        "abx_col_a": "A buy %",
        "abx_col_b": "B sell %",
        "abx_col_x": "X neutral %",
        "abx_col_com": "C Com",
        "abx_col_turnover": "Turnover",
        "abx_col_volume": "Volume",
        "abx_col_source": "Source",
        "abx_legend": "C Com colours (in Excel): LC / SP bullish orange; LP / SC bearish blue; NEUTRAL grey. A+B+X always equals 100% and follows the turnover / volume selector above.",
        "login_title": "Sign in · HSI options board",
        "login_hint": "Authorised users only. Enter your account and password.",
        "login_username": "Username",
        "login_password": "Password",
        "login_remember": "Remember me (12 hours)",
        "login_submit": "Sign in",
        "login_failed": "Invalid username or password, or account disabled.",
        "login_locked": "Too many attempts. Try again in {seconds} seconds.",
        "login_no_admin": "No admin account yet; run scripts/init_admin.py on the server.",
        "login_file_corrupt": "User store is unreadable, sign-in refused to protect the system; check data/users.json on the server.",
        "login_footer": "Accounts live on this server; passwords are PBKDF2 hashes. Avoid 'Remember me' on shared computers.",
        "admin_panel_title": "Administrator",
        "admin_signed_in": "Signed in: {user} ({role})",
        "admin_last_login": "Last sign-in: {ts}",
        "role_admin": "Admin",
        "role_viewer": "Viewer",
        "admin_change_pw": "Change password",
        "admin_old_pw": "Current password",
        "admin_new_pw": "New password (min 8 chars)",
        "admin_new_pw_confirm": "Confirm new password",
        "admin_save_pw": "Update password",
        "admin_pw_saved": "Password updated; sessions on other devices are invalidated.",
        "admin_pw_mismatch": "New passwords do not match.",
        "admin_user_mgmt": "User management",
        "admin_add_user": "Add user (admin only)",
        "admin_new_username": "New username",
        "admin_new_user_pw": "Initial password",
        "admin_new_user_role": "Role",
        "admin_add_submit": "Create account",
        "admin_add_done": "Created {user}",
        "admin_no_self_signup": "No public sign-up; only an admin can add accounts here.",
        "admin_logout": "Sign out",
        "admin_security_note": "Passwords and session tokens never enter code or Git; use HTTPS.",
        "admin_err_bad_username": "Username must be 3-64 alphanumerics or _-.@",
        "admin_err_short_password": "Password must be at least 8 characters.",
        "admin_err_bad_role": "Invalid role.",
        "admin_err_exists": "Account already exists.",
        "admin_err_wrong_old_password": "Current password is incorrect.",
        "admin_err_no_user": "User not found.",
        "admin_err_users_file_corrupt": "User store is corrupt.",
        "acct_user": "User",
        "acct_guest": "Guest",
        "acct_remaining": "{n} uses left",
        "acct_pro": "Pro · unlimited",
        "acct_upgrade": "Upgrade to Pro",
        "acct_manage": "Manage subscription",
        "acct_contact": "Contact: Techlife2027@gmail.com",
        "acct_ai_disclaimer": "AI-generated content may be inaccurate",
        "acct_dialog_title": "Account",
        "acct_login_required": "Sign in or create an account before upgrading; the board itself needs no login.",
        "acct_mode": "",
        "acct_login_tab": "Sign in",
        "acct_register_tab": "Create account",
        "acct_email": "Email",
        "acct_password": "Password",
        "acct_confirm": "Confirm password",
        "acct_submit_login": "Sign in",
        "acct_submit_register": "Create account",
        "acct_err_mismatch": "Passwords do not match.",
        "acct_err_bad_email": "Enter a valid email address.",
        "acct_err_short_password": "Password must be at least 8 characters.",
        "acct_err_exists": "This email is already registered; please sign in.",
        "acct_err_invalid": "Incorrect email or password.",
        "acct_error_generic": "Could not complete this right now. Please try again later.",
        "acct_quota_end": "No uses left. Upgrade to Pro to continue.",
        "acct_plan_title": "Choose a plan",
        "acct_plan_pick": "Plan",
        "acct_plan_monthly": "Monthly HK$88",
        "acct_plan_quarterly": "Quarterly HK$198",
        "acct_plan_yearly": "Yearly HK$688",
        "acct_checkout_cta": "Continue to checkout",
        "acct_checkout_hint": "One click opens Stripe checkout in a new tab. After paying, click the green button on Stripe's page to return immediately instead of waiting for the automatic redirect; this page upgrades to Pro automatically.",
        "acct_checkout_retry": "Retry",
        "acct_checkout_open": "Open checkout",
        "acct_portal_open": "Open billing portal",
        "acct_login_btn": "Sign in",
        "acct_logout_btn": "Sign out",
        # Administrator console (gear -> sign-in -> user management)
        "adm_gear_help": "Administrator",
        "adm_login_title": "Administrator sign-in",
        "adm_login_hint": "Enter the admin account and password. The board itself stays public.",
        "adm_not_configured": "Admin credentials are not configured on the server; console disabled.",
        "adm_username": "Admin account",
        "adm_password": "Admin password",
        "adm_login_btn": "Open admin console",
        "adm_back": "Back to board",
        "adm_login_locked": "Too many attempts. Try again in {seconds} seconds.",
        "adm_login_failed": "Incorrect account or password. Check capitalisation and full-width symbols (e.g. $ vs ￥/＄), and remove leading/trailing spaces.",
        "adm_security_note": "Admin credentials and session tokens never enter code or Git; use HTTPS.",
        "adm_panel_title": "User management",
        "adm_signed_in": "Administrator: {user}",
        "adm_logout": "Sign out of console",
        "adm_total_users": "{n} account(s)",
        "adm_no_users": "No user accounts yet.",
        "adm_col_email": "Email",
        "adm_col_tier": "Plan",
        "adm_col_status": "Status",
        "adm_col_used": "Used",
        "adm_col_remaining": "Left",
        "adm_col_login_count": "Sign-ins",
        "adm_col_created": "Created",
        "adm_col_last_login": "Last sign-in",
        "adm_tier_free": "Free",
        "adm_tier_pro": "Pro",
        "adm_status_active": "Active",
        "adm_status_disabled": "Disabled",
        "adm_unlimited": "Unlimited",
        "adm_add_title": "Add user",
        "adm_add_email": "Email address",
        "adm_add_password": "Initial password (preset 1234567)",
        "adm_add_tier": "Plan",
        "adm_add_submit": "Create user",
        "adm_add_ok": "Created {email}; initial password: {password}",
        "adm_add_err_exists": "This email already exists.",
        "adm_add_err_email": "Enter a valid email address.",
        "adm_add_err_pw": "Password must be at least 6 characters.",
        "adm_manage_title": "Manage selected user",
        "adm_select_user": "Select user",
        "adm_recent_logins": "Last 5 sign-in times",
        "adm_no_logins": "No sign-in records yet",
        "adm_set_pro": "Set to Pro",
        "adm_set_free": "Set to Free",
        "adm_disable": "Disable account",
        "adm_enable": "Enable account",
        "adm_reset_usage": "Reset used count",
        "adm_new_pw": "New password (preset 1234567)",
        "adm_reset_pw_btn": "Update password",
        "adm_reset_pw_ok": "Password is now {password}; that user's old sessions are invalidated.",
        "adm_op_ok": "Updated {email}",
        "adm_op_fail": "Could not complete the action. Please try again.",
        "adm_delete_warn": "Deleting removes only local account, usage and sign-in records; it does not cancel a Stripe subscription.",
        "adm_delete_confirm": "I confirm deleting this user and their local records",
        "adm_delete": "Delete user",
        "adm_delete_ok": "Deleted {email}",
        "adm_guests_title": "Guest activity (not signed in)",
        "adm_total_guests": "{n} guest(s)",
        "adm_no_guests": "No guest activity yet.",
        "adm_col_guest_id": "Guest ID",
        "adm_col_first_seen": "First seen",
        "adm_col_last_seen": "Last seen",
        "adm_col_manual_refresh": "Manual refresh",
        "adm_col_excel_export": "Excel export",
        "adm_col_ai_insight": "AI insight",
        "adm_guests_note": "Guests are identified by a browser cookie; a different browser or clearing cookies counts as a new guest.",
        "tab_live": "Live board",
        "sim_tab": "Simulator & backtest",
        "nav_title": "Sections (click to switch)",
        "nav_hint": "Blue filled = current section; white with blue outline = other sections you can click. Backtest and live simulator are member-only.",
        "sim_title": "Backtest",
        "sim_members_only": "Backtest and live simulator are for registered users only. Please sign in or register first.",
        "sim_login_btn": "Sign in / Register",
        "sim_signed_in": "Signed in as {email}",
        "sim_data_title": "Historical option chain",
        "sim_data_summary": "{days} trading days and {rows} contract rows ingested ({first} to {last}).",
        "sim_data_empty": "Historical data is still loading; please try again shortly.",
        "sim_window_title": "Backtest window",
        "sim_window_hint": "Rulesets and backtests share one event-replay engine; orders always fill on the day after the signal to avoid look-ahead.",
        "sim_disclaimer": "Simulation and research only, not investment advice. AI-generated content may be inaccurate.",
        "sim_rules_title": "Rulesets",
        "sim_rules_select": "Ruleset",
        "sim_rules_new": "New ruleset",
        "sim_rules_new_name": "New ruleset name",
        "sim_rules_copy": "Duplicate",
        "sim_rules_delete": "Delete",
        "sim_rules_save": "Save rules",
        "sim_rules_saved": "Saved ruleset {name}",
        "sim_rules_preset": "Preset",
        "sim_rules_apply": "Apply",
        "sim_rules_none": "No rulesets yet. Create one or apply a preset.",
        "sim_editor_title": "Rule editor",
        "sim_editor_hint": "Exchange rules (HK$50 per point, 1-point tick, European exercise, HK$10.54/side/contract) are fixed.",
        "sim_group_selection": "1. Contract selection",
        "sim_group_entry": "2. Entry signals",
        "sim_group_order": "3. Order structure",
        "sim_group_exit": "4. Exits",
        "sim_group_cost": "5. Execution costs",
        "sim_group_risk": "6. Capital & risk",
        "sim_group_session": "7. Sessions",
        "sim_capital": "Initial capital (HK$)",
        "sim_field_expiries": "Expiry months",
        "sim_exp_near": "Near", "sim_exp_next": "Next", "sim_exp_quarter": "Quarter",
        "sim_field_strikes_around_atm": "Strikes around ATM",
        "sim_field_min_oi": "Minimum open interest",
        "sim_field_min_volume": "Minimum volume",
        "sim_field_min_premium": "Minimum premium (points)",
        "sim_field_max_days_to_expiry": "Max trading days to expiry",
        "sim_field_exit_before_expiry_days": "Close N trading days before expiry",
        "sim_field_signals": "Entry signals",
        "sim_sig_oi_change": "Open-interest change", "sim_sig_volume_surge": "Volume surge",
        "sim_sig_wall_break": "Call/Put wall break", "sim_sig_always": "Every day",
        "sim_field_signal_mode": "Signal combination",
        "sim_mode_any": "Any", "sim_mode_all": "All",
        "sim_field_oi_change_min": "OI change threshold",
        "sim_field_volume_surge_multiple": "Volume surge multiple",
        "sim_field_wall_break_points": "Wall-break points",
        "sim_field_direction": "Direction",
        "sim_dir_auto": "Auto (momentum)", "sim_dir_call": "Bullish only", "sim_dir_put": "Bearish only",
        "sim_field_momentum_lookback": "Momentum lookback days",
        "sim_field_cooldown_days": "Entry cooldown days",
        "sim_field_max_entries_per_day": "Max entries per day",
        "sim_field_structure": "Order structure",
        "sim_struct_long_call": "Long call", "sim_struct_long_put": "Long put",
        "sim_struct_short_call": "Short call", "sim_struct_short_put": "Short put",
        "sim_struct_bull_call_spread": "Bull call spread", "sim_struct_bear_put_spread": "Bear put spread",
        "sim_field_lots": "Contracts",
        "sim_field_spread_width_strikes": "Spread width (strikes)",
        "sim_field_strike_offset": "Strike offset (strikes)",
        "sim_field_take_profit_pct": "Take profit (%)",
        "sim_field_stop_loss_pct": "Stop loss (%)",
        "sim_field_max_hold_days": "Max holding trading days",
        "sim_field_commission_per_side": "Commission (HK$/side/contract)",
        "sim_field_exchange_fee": "Exchange fee + SFC levy (fixed HK$10.54)",
        "sim_field_slippage_ticks": "Slippage (ticks)",
        "sim_field_spread_points": "Assumed bid/ask spread (points)",
        "sim_field_fill": "Fill price source",
        "sim_fill_oqp": "Official quoted price", "sim_fill_mid": "Day high/low mid",
        "sim_fill_auto": "Prefer real Futu bid/ask",
        "sim_field_max_positions": "Max open positions",
        "sim_field_max_premium_pct": "Max premium per trade (%)",
        "sim_field_max_margin_pct": "Max short exposure (%)",
        "sim_field_daily_loss_limit": "Daily loss limit (HK$)",
        "sim_field_entry_on_expiry_week": "Allow entry in expiry week",
        "sim_range_preset": "Range preset",
        "sim_range_all": "All", "sim_range_3m": "Last 3 months", "sim_range_6m": "Last 6 months",
        "sim_range_1y": "Last 1 year", "sim_range_custom": "Custom",
        "sim_start": "Start trading day", "sim_end": "End trading day",
        "sim_walk": "Walk-forward validation", "sim_walk_windows": "Windows",
        "sim_run": "Run backtest", "sim_running": "Replaying trading days…",
        "sim_result_title": "Backtest results",
        "sim_warn_title": "Assumptions & limitations",
        "sim_no_trades": "No fills. Try relaxing signals or contract filters.",
        "sim_trades_title": "Trade log",
        "sim_error": "Backtest failed: {error}",
        "sim_metric_end_equity": "End equity", "sim_metric_total_return_pct": "Total return",
        "sim_metric_annualized_pct": "Annualised", "sim_metric_max_drawdown_pct": "Max drawdown",
        "sim_metric_sharpe": "Sharpe", "sim_metric_trades": "Trades",
        "sim_metric_win_rate_pct": "Win rate", "sim_metric_fees_total": "Fees",
        "sim_futu_title": "Futu close snapshots",
        "sim_futu_summary": "{days} days, {rows} contract rows, {quoted} with real bid/ask.",
        "sim_futu_empty": "Not captured yet; runs daily at 16:45.",
        "sim_walk_title": "Walk-forward results",
        "sim_walk_hint": "Splits the chosen period into N equal segments and backtests each one independently with the same rules, so you can see whether performance is stable or the strategy is overfitted to one market regime.",
        # --- three-way navigation + backtest quota -------------------------
        "tab_backtest": "Backtest",
        "tab_paper": "Live simulator",
        "sim_quota_left": "Remaining uses: {n} (each backtest costs 1)",
        "sim_quota_unlimited": "Pro: unlimited backtests",
        "sim_quota_disabled": "No uses left; upgrade to run more backtests.",
        "sim_charge_note": "Running a backtest costs 1 credit.",
        "adm_col_backtest": "Backtest",
        # --- ① A/B/X real-time indicator cards -----------------------------
        "abx_metrics_title": "A/B/X intraday flow metrics",
        "abx_metric_a": "A aggressive buy %",
        "abx_metric_b": "B aggressive sell %",
        "abx_metric_x": "X neutral %",
        "abx_metric_net": "Bullish net (HK$)",
        "abx_metric_strength": "Direction strength A/(A+B)",
        "abx_metrics_caption": "Consensus **{com}** · top-3 strike concentration {top3:.1f}% · bull/bear ratio {ratio} · tick coverage {real}/{total} · {source}",
        "abx_metrics_hint": "A/B/X describes today's traded flow only, not open interest; without tick samples it is approximated from price change and r.",
        "abx_source_tick": "real ticks",
        "abx_source_proxy": "proxy",
        "abx_metric_none": "—",
        # --- ② snapshot coverage shown on the backtest page ----------------
        "sim_abx_title": "Daily A/B/X snapshots",
        "sim_abx_summary": "{days} days, {rows} contract-level A/B/X rows, {ticks} ticks in total.",
        "sim_abx_empty": "Not captured yet; runs daily at 16:50.",
        "sim_intraday_title": "5-minute chain snapshots",
        "sim_intraday_summary": "{bars} bars, {rows} contract rows ({first} to {last}); last 6 months retained.",
        "sim_intraday_empty": "Not captured yet; runs every 5 minutes during market hours.",
        # --- live paper-trading simulator ----------------------------------
        "paper_title": "Live simulator",
        "paper_members_only": "The live simulator is for registered users only. Please sign in or register first.",
        "paper_hint": "Once enabled the server applies the rules every 5 minutes; no browser needs to stay open and no real orders are placed.",
        "paper_status_running": "Running",
        "paper_status_stopped": "Stopped",
        "paper_status_none": "Not enabled",
        "paper_col_started": "Started", "paper_col_last": "Last run",
        "paper_col_cash": "Cash (HK$)", "paper_col_equity": "Equity (HK$)",
        "paper_col_pnl": "Cumulative P&L (HK$)", "paper_col_positions": "Positions",
        "paper_ruleset": "Ruleset (synced with Backtest)", "paper_no_rules": "Create or apply a ruleset on the Backtest page first.",
        "paper_rules_title": "Live simulator rules (inherited from Backtest, editable)",
        "paper_rules_hint": "The ruleset and editor values follow the current selection on the Backtest page. You can change them here; enabling uses the values on screen.",
        "paper_rules_locked": "Running: the ruleset name stays \"{name}\"; parameters below can still be changed and applied with \"Apply changes\", effective on the next 5-minute run.",
        "paper_apply": "Apply changes to the running simulator",
        "paper_applied": "Changes applied; effective from the next 5-minute run. Existing positions and P&L are kept.",
        "paper_start": "Enable live simulator", "paper_stop": "Stop", "paper_reset": "Reset account",
        "paper_started": "Enabled; the server runs it every 5 minutes during market hours.",
        "paper_stopped": "Stopped.", "paper_reset_done": "Account reset.",
        "paper_positions_title": "Open positions", "paper_events_title": "Event log",
        "paper_empty": "No data yet",
        "paper_data_title": "Intraday data coverage",
        "paper_data_summary": "{bars} 5-minute bars, {rows} contract rows; last {last}.",
        "paper_data_empty": "No 5-minute snapshots yet; captured every 5 minutes during market hours.",
        "paper_col_time": "Time", "paper_col_kind": "Event", "paper_col_detail": "Detail",
        "paper_col_pnl_col": "P&L", "paper_col_equity_col": "Equity",
        "paper_col_expiry": "Expiry", "paper_col_strike": "Strike", "paper_col_cp": "C/P",
        "paper_col_qty": "Side", "paper_col_lots": "Lots", "paper_col_entry": "Entry points",
        "paper_col_structure": "Structure", "paper_col_opened": "Opened at",
        "paper_disclaimer": "Simulation and research only, not investment advice. AI-generated content may be inaccurate.",
    },
}

_BOARD_KEYS = {"near": "board_near", "next": "board_next", "quarter": "board_quarter"}


def get_lang() -> str:
    return st.session_state.get("lang", DEFAULT_LANG)


def t(key: str, **kwargs: Any) -> str:
    lang = get_lang()
    template = _MESSAGES.get(lang, {}).get(key)
    if template is None:
        template = _MESSAGES["en"].get(key)
    if template is None:
        template = _MESSAGES["zh-Hant"].get(key, key)
    template = textwrap.dedent(template).strip() if isinstance(template, str) else template
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError, ValueError, TypeError):
        # A mismatched value (e.g. "—" into {sample:,}) must never blank the
        # whole dashboard. Degrade to plain placeholder substitution instead.
        out = template
        for name, value in kwargs.items():
            out = re.sub(
                r"\{" + re.escape(name) + r"(?::[^}]*)?\}",
                str(value),
                out,
            )
        return out


def palace_new(key: str) -> str:
    """Primary, data-oriented name for a palace key."""
    return t(f"palace_new_{key}")


def palace_old(key: str) -> str:
    """Original Zi Wei palace name, shown in small type."""
    return t(f"palace_short_{key}")


def palace_full(key: str) -> str:
    """New name first with the old palace name in parentheses.

    e.g. ``資金流（原：財帛）`` or ``Flow (old: Wealth)``.
    """
    return t("ziwei_name_full", new=palace_new(key), old=palace_old(key))


def board_label(label_key: str) -> str:
    msg_key = _BOARD_KEYS.get(label_key, label_key)
    if msg_key in _MESSAGES.get(get_lang(), {}):
        return t(msg_key)
    return t(label_key) if label_key in _MESSAGES.get(get_lang(), {}) else label_key


def _lang_from_label(choice: Any) -> str:
    keys = list(_LANG_LABELS.keys())
    labels = list(_LANG_LABELS.values())
    return keys[labels.index(choice)] if choice in labels else DEFAULT_LANG


def sync_lang_from_widget(key: str = "lang_select") -> None:
    """Apply a pending language choice BEFORE anything is rendered.

    Streamlit writes the new selectbox value to session_state just before the
    rerun, but ``lang`` is a plain session_state field that used to be updated
    only inside ``render_lang_select`` — after the page title and the sidebar
    account header had already been rendered with the OLD language. That made
    a switch show Chinese when English was picked (and vice versa) until the
    next interaction. Call this at the very top of the script and as the
    selectbox's on_change callback so the switch takes effect immediately.
    """
    choice = st.session_state.get(key)
    if choice in _LANG_LABELS.values():
        st.session_state.lang = _lang_from_label(choice)


def render_lang_select(key: str = "lang_select") -> None:
    """Language switch, reusable on the login page and the main header."""
    if "lang" not in st.session_state:
        st.session_state.lang = DEFAULT_LANG
    sync_lang_from_widget(key)
    labels = list(_LANG_LABELS.values())
    keys = list(_LANG_LABELS.keys())
    idx = keys.index(st.session_state.lang) if st.session_state.lang in keys else 0
    choice = st.selectbox(
        "language",
        labels,
        index=idx,
        key=key,
        label_visibility="collapsed",
        on_change=sync_lang_from_widget,
        args=(key,),
    )
    st.session_state.lang = _lang_from_label(choice)


def render_title_and_lang(with_gear: bool = False):
    """Render the title row. Optionally return a right-most gear column slot."""
    if "lang" not in st.session_state:
        st.session_state.lang = DEFAULT_LANG
    if with_gear:
        title_col, lang_col, gear_col = st.columns([5.5, 1, 0.55])
    else:
        title_col, lang_col = st.columns([5.5, 1])
        gear_col = None
    with title_col:
        st.title(t("app_title"))
    with lang_col:
        render_lang_select(key="main_lang_select")
    return gear_col