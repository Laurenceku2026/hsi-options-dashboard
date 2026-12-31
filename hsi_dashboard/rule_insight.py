"""Deterministic four-dimension read when the LLM returns nothing.

Uses the same context as the AI read: OIC stock, A/B/X traded flow, ΔOI
heatmap and technicals. Never produces orders or guaranteed returns.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

from hsi_dashboard.i18n import get_lang


def _context_lines(ctx: Dict[str, Any], lang: str) -> Tuple[str, str, str]:
    flow_p = ctx.get("flow_profile") or {}
    tech_p = ctx.get("technical_profile") or {}
    heat_p = ctx.get("heatmap_profile") or {}
    legacy_tech = ctx.get("technical_hint", "") or "—"

    if flow_p.get("available"):
        sp = flow_p.get("shares_pct", {})
        flow_line = (
            f"當日 A/B/X 資金流（{flow_p.get('metric', 'turnover')}）："
            f"看漲側 LC+SP 約 {sp.get('bullish', 0)}%、"
            f"看跌側 LP+SC 約 {sp.get('bearish', 0)}%、中性 {sp.get('neutral', 0)}%。"
            if lang.startswith("zh")
            else (
                f"Today's A/B/X flow ({flow_p.get('metric', 'turnover')}): "
                f"bullish LC+SP {sp.get('bullish', 0)}%, bearish LP+SC {sp.get('bearish', 0)}%, "
                f"neutral {sp.get('neutral', 0)}%."
            )
        )
    else:
        flow_line = (
            "當日資金流資料不足，方向判斷可信度下降。"
            if lang.startswith("zh")
            else "Insufficient flow data; lower confidence on direction."
        )

    cross = ctx.get("cross_month_totals") or {}
    if cross.get("available"):
        months = cross.get("by_month") or []
        top = max(months, key=lambda r: float(r.get("total", 0)), default=None)
        b = cross.get("bucket_totals") or {}
        conc = (
            f"資金最集中 {top.get('expiry', '—')}（佔 {top.get('total_share_pct', '—')}%）"
            if top else ""
        )
        if lang.startswith("zh"):
            flow_line += (
                f"全市場合計（{cross.get('metric', 'turnover')}）：LC {b.get('lc', 0):,.0f}、"
                f"SP {b.get('sp', 0):,.0f}、LP {b.get('lp', 0):,.0f}、SC {b.get('sc', 0):,.0f}；"
                f"Bullish {cross.get('bullish_pct', '—')}%、Bearish {cross.get('bearish_pct', '—')}%、"
                f"淨額 (LC+SP)-(LP+SC) {float(cross.get('net', 0)):+,.0f}；{conc}。"
                "（與上述資金流同源，只作跨月份聚合對照，不可相加。）"
            )
        else:
            flow_line += (
                f" Cross-month totals ({cross.get('metric', 'turnover')}): "
                f"LC {b.get('lc', 0):,.0f}, SP {b.get('sp', 0):,.0f}, "
                f"LP {b.get('lp', 0):,.0f}, SC {b.get('sc', 0):,.0f}; "
                f"bullish {cross.get('bullish_pct', '-')}%, bearish {cross.get('bearish_pct', '-')}%, "
                f"net (LC+SP)-(LP+SC) {float(cross.get('net', 0)):+,.0f}; "
                f"largest month {top.get('expiry', '-') if top else '-'} "
                f"({top.get('total_share_pct', '-') if top else '-'}% of total). "
                "(Same flow as above, aggregated across months - correlate, never add.)"
            )

    if tech_p.get("available"):
        gate = (
            "時段容許方向判斷"
            if tech_p.get("session_allows_signal")
            else "9:15–9:30 只觀察不出方向"
        ) if lang.startswith("zh") else (
            "session allows a directional view"
            if tech_p.get("session_allows_signal")
            else "9:15-9:30 observe only"
        )
        tech_line = (
            f"技術面 RSI14 {tech_p.get('rsi14', '—')}、SMA89 {tech_p.get('sma89', '—')}、"
            f"現價距 SMA89 {tech_p.get('spot_minus_sma89', '—')} 點；{gate}。"
            if lang.startswith("zh")
            else (
                f"Technicals: RSI14 {tech_p.get('rsi14', '-')}, SMA89 {tech_p.get('sma89', '-')}, "
                f"spot-SMA89 {tech_p.get('spot_minus_sma89', '-')} pts; {gate}."
            )
        )
    else:
        tech_line = legacy_tech

    doi_line = (
        ""
        if heat_p.get("delta_oi_available")
        else (
            "ΔOI 全為 0（無昨日 OI 快照），增減倉可信度下降。"
            if lang.startswith("zh")
            else "ΔOI is all zero (no yesterday snapshot); lower confidence on position changes."
        )
    )
    return flow_line, tech_line, doi_line


def _abx_lines(ctx: Dict[str, Any], lang: str) -> Tuple[str, str]:
    """A/B/X indicator cards + cross-board A/B/X comparison for the local read."""
    abx = ctx.get("abx_profile") or {}
    if not abx.get("available"):
        return "", ""
    zh = lang.startswith("zh")
    state = str(abx.get("state", "—"))
    line = (
        f"A/B/X 指標卡：A 主動買 {abx.get('a_pct', '—')}%、B 主動賣 {abx.get('b_pct', '—')}%、"
        f"X 中性 {abx.get('x_pct', '—')}%（{state}），方向強度 A/(A+B) "
        f"{abx.get('strength_a_over_a_plus_b_pct', '—')}%、bias {abx.get('bias_a_minus_b', '—')}；"
        f"共識合約 {abx.get('dominant_c_com', '—')}、Top3 行使價集中度 "
        f"{abx.get('top3_strike_concentration_pct', '—')}%、看漲/看跌比 "
        f"{abx.get('bull_bear_ratio', '—')}、逐筆覆蓋 "
        f"{abx.get('tick_contracts', '—')}/{abx.get('contracts_total', '—')}"
        f"（{abx.get('tick_coverage_pct', '—')}%）。"
        if zh
        else (
            f"A/B/X cards: A aggressive buy {abx.get('a_pct', '-')}%, "
            f"B aggressive sell {abx.get('b_pct', '-')}%, X neutral {abx.get('x_pct', '-')}% "
            f"({state}); strength A/(A+B) {abx.get('strength_a_over_a_plus_b_pct', '-')}%, "
            f"bias {abx.get('bias_a_minus_b', '-')}; consensus {abx.get('dominant_c_com', '-')}, "
            f"top-3 strike concentration {abx.get('top3_strike_concentration_pct', '-')}%, "
            f"bull/bear {abx.get('bull_bear_ratio', '-')}, tick coverage "
            f"{abx.get('tick_contracts', '-')}/{abx.get('contracts_total', '-')} "
            f"({abx.get('tick_coverage_pct', '-')}%)."
        )
    )
    parts = []
    for row in ctx.get("tri_board_overview") or []:
        if row.get("a_pct") is None:
            continue
        parts.append(
            f"{row.get('board', '—')} A/B/X {row.get('a_pct')}/{row.get('b_pct')}/{row.get('x_pct')}%"
            f"（{row.get('abx_state', '—')}）"
        )
    board_line = (
        ("三盤 A/B/X 對照：" + "；".join(parts) + "。") if zh
        else ("Cross-board A/B/X: " + "; ".join(parts) + ".")
    ) if parts else ""
    return line, board_line


def generate_rule_insight(ctx: Dict[str, Any]) -> str:
    lang = get_lang()
    spot = ctx.get("spot_hsi", 0)
    call_w = ctx.get("nearest_call_wall")
    put_w = ctx.get("nearest_put_wall")
    board = ctx.get("board", "")
    expiry = ctx.get("expiry", "")
    res_line = ctx.get("resonance_detail", "")
    aligned = ctx.get("resonance_aligned")
    bull = ctx.get("near_month_bull_share_pct", 50)
    profile = ctx.get("oic_profile") or {}
    flow_line, tech_line, doi_line = _context_lines(ctx, lang)
    abx_line, abx_board_line = _abx_lines(ctx, lang)

    top_c = profile.get("top_call_oic_any") or []
    top_p = profile.get("top_put_oic_any") or []
    max_call = top_c[0] if top_c else {}
    max_put = top_p[0] if top_p else {}

    if lang.startswith("zh"):
        pos_call = f"{call_w:,.0f}" if call_w else "—"
        pos_put = f"{put_w:,.0f}" if put_w else "—"
        dist_c = f"{float(call_w) - float(spot):+.0f} 點" if call_w else "—"
        dist_p = f"{float(put_w) - float(spot):+.0f} 點" if put_w else "—"
        res_yes = "是" if aligned else "否"
        mc = max_call.get("strike", "—")
        mp = max_put.get("strike", "—")
        mc_oic = max_call.get("oic_hkd_m", "—")
        mp_oic = max_put.get("oic_hkd_m", "—")
        return f"""*（本地規則解讀；模型 API 無正文時自動啟用，非下單建議）*

**1. 四維對照解讀**
{board}（到期 {expiry}）恒指 **{spot:,.2f}**。最近 Call 牆 **{pos_call}**（現價 {dist_c}）；最近 Put 牆 **{pos_put}**（現價 {dist_p}）。最大 OIC 堆積：Call **{mc}**（約 {mc_oic} 百萬港元）、Put **{mp}**（約 {mp_oic} 百萬港元）。{flow_line}{abx_line}{tech_line}

**2. 三盤共振與分歧**
三盤共振：**{res_yes}**（{res_line}）。近月看多力量約 **{bull}%**（ΔOI 權重估算）。OIC 存量與 A/B/X 流量只可相關性對照，abx_profile 與 flow_profile 為同源兩種切法亦不可相加；若兩者方向相反，以「牆位定區間、流量定當日力道」分開解讀。{abx_board_line}

**3. 策略傾向**
價在牆與牆之間時，偏 **SP/SC** 區間收租思路；須同時看到「放量突破牆 + 資金流配合 + 技術面不衝突」才轉 **LC/LP** 順勢。{tech_line}

**4. 風險與止損**
牆位可被突破；A/B/X 只反映當日成交（真實逐筆上限每合約最近 1000 筆），不代表持倉或平倉，與 OIC 存量不可相加。{doi_line}

**5. 操作建議（假設性情景，非下單指令）**
- 區間：若價格維持 {pos_put}–{pos_call} 且資金流未明顯偏一側，則以區間思路為主，貼近牆位減倉、突破即離場。
- 上破：若站穩 Call 牆 {pos_call} 上方，且 LC+SP 資金流轉強、RSI14 未極端超買，才考慮 **LC** 順勢；否則視為假突破。
- 下破：若失守 Put 牆 {pos_put} 且 LP+SC 資金流放大，則勿盲目抄底，等待下一支撐或 **SP** 對沖思路。

僅供學習與情景討論，不構成投資建議。"""

    pos_call = f"{call_w:,.0f}" if call_w else "—"
    pos_put = f"{put_w:,.0f}" if put_w else "—"
    return f"""*(Local rule-based read when the API returns no text; not advice.)*

**1. Four-dimension read** — {board} exp {expiry}, spot **{spot:,.2f}**. Call wall **{pos_call}**, Put wall **{pos_put}**. {flow_line} {abx_line} {tech_line}

**2. Resonance & divergence** — Resonance: **{aligned}**. {res_line}. Bull share ~**{bull}%**. OIC stock and A/B/X flow can only be correlated, never added; abx_profile and flow_profile are two splits of the same flow, also never added; if they disagree, read walls as range and flow as today's force. {abx_board_line}

**3. Bias** — Range: SP/SC between walls; shift to LC/LP only on a wall break + confirming flow + non-conflicting technicals.

**4. Risk / stops** — Walls break; A/B/X is today's traded flow (latest 1000 ticks per contract), not positions or closing trades, and must not be added to OIC stock. {doi_line}

**5. Action ideas (hypothetical, NOT orders)**
- Range: if spot stays {pos_put}-{pos_call} and flow is balanced, keep a range approach; reduce near walls, exit on break.
- Upside: if spot holds above Call wall {pos_call} AND LC+SP flow strengthens AND RSI14 is not extremely overbought, then consider LC; otherwise treat as a false break.
- Downside: if Put wall {pos_put} breaks AND LP+SC flow expands, avoid bottom-fishing; wait for next support or an SP hedge.

For study and scenario discussion only; not investment advice."""
