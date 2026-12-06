"""Deterministic OIC / wall read when LLM returns nothing."""

from __future__ import annotations

from typing import Any, Dict

from hsi_dashboard.i18n import get_lang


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
    tech = ctx.get("technical_hint", "") or "—"
    profile = ctx.get("oic_profile") or {}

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

**1. 盤面解讀**  
{board}（到期 {expiry}）恒指 **{spot:,.2f}**。最近 Call 牆 **{pos_call}**（現價 {dist_c}）；最近 Put 牆 **{pos_put}**（現價 {dist_p}）。最大 OIC 堆積：Call **{mc}**（約 {mc_oic} 百萬港元 OIC）、Put **{mp}**（約 {mp_oic} 百萬港元 OIC）。三盤共振：**{res_yes}**（{res_line}）。

**2. 策略傾向**  
價在牆與牆之間時，偏 **SP/SC** 區間收租思路；若放量逼近並突破 Call 牆，才轉 **LC** 順勢；跌破 Put 牆則警惕下行、可觀察 **SP/LP** 方向（須自設止損）。近月看多力量約 **{bull}%**（ΔOI 權重估算）。

**3. 風險與止損**  
牆位可被突破；無逐筆時流向標籤僅供參考。**{tech}**

**4. 操作提示（假設情景）**  
- 區間：在 Put 牆 {pos_put} 與 Call 牆 {pos_call} 之間，以小倉位賣方策略為主，突破牆位即減倉。  
- 上破：收復並站穩 Call 牆 {pos_call} 上方再考慮 **LC** 順勢。  
- 下破：失守 Put 牆 {pos_put} 下方勿盲目抄底，等待下一支撐或 **SP** 對沖思路。"""

    pos_call = f"{call_w:,.0f}" if call_w else "—"
    pos_put = f"{put_w:,.0f}" if put_w else "—"
    return f"""*(Local rule-based read when the API returns no text; not advice.)*

**Read** — {board} exp {expiry}, spot **{spot:,.2f}**. Call wall **{pos_call}**, Put wall **{pos_put}**. Resonance: **{aligned}**. {res_line}. Bull share ~**{bull}%**.

**Bias** — Range: favor SP/SC between walls; breakout above Call / below Put: directional LC/SP-LP with stops.

**Risk** — Walls break; no tick data. {tech}

**Ideas (hypothetical)** — Scale near walls {pos_put}–{pos_call}; LC only on sustained break above Call; reduce size on Put break."""