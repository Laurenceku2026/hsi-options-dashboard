from __future__ import annotations

import concurrent.futures
import json
import re
import textwrap
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd
import streamlit as st

from hsi_dashboard.algorithm import ResonanceResult, WallSummary
from hsi_dashboard.config import (
    ai_insight_enabled,
    deepseek_api_key,
    deepseek_base_url,
    deepseek_model,
)
from hsi_dashboard.i18n import get_lang, t
from hsi_dashboard.rule_insight import generate_rule_insight
from hsi_dashboard.technical import enrich_technicals, hk_session_allows_signal
from hsi_dashboard.turnover_flow import (
    FLOW_CN,
    FLOW_LC,
    FLOW_LP,
    FLOW_PN,
    FLOW_SC,
    FLOW_SP,
    flow_totals,
    net_table,
)


def _widget_key(raw: str) -> str:
    return re.sub(r"[^0-9A-Za-z_]+", "_", raw)


def _json_safe(value: Any) -> Any:
    """Convert numpy/pandas scalars for stdlib json.dumps."""
    if value is None:
        return None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, float) and (np.isnan(value) or np.isinf(value)):
        return None
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _top_oic_rows(df: pd.DataFrame, spot: float, n: int = 5) -> Dict[str, Any]:
    work = df[(df["open_interest"] > 0) & df["oic_hkd"].notna()].copy()
    calls = work[work["option_type"] == "CALL"].sort_values("oic_hkd", ascending=False).head(n)
    puts = work[work["option_type"] == "PUT"].sort_values("oic_hkd", ascending=False).head(n)

    def rows(side: pd.DataFrame) -> list:
        out = []
        for _, r in side.iterrows():
            out.append(
                {
                    "strike": float(r["strike_price"]),
                    "oi": float(r["open_interest"]),
                    "oic_hkd_m": round(float(r["oic_hkd"]) / 1e6, 2),
                    "delta_oi": float(r.get("delta_oi", 0)),
                    "flow": str(r.get("flow_tag", "—")),
                }
            )
        return out

    return {
        "spot": round(float(spot), 2),
        "top_call_oic_above_spot": rows(calls[calls["strike_price"] > spot]),
        "top_put_oic_below_spot": rows(puts[puts["strike_price"] < spot]),
        "top_call_oic_any": rows(calls),
        "top_put_oic_any": rows(puts),
    }


def _flow_profile(flow: Optional[pd.DataFrame], value_col: str) -> Dict[str, Any]:
    """A/B/X turnover distribution - today's traded FLOW (not OI stock)."""
    if flow is None or flow.empty:
        return {"available": False, "metric": value_col}
    totals = flow_totals(flow)
    grand = sum(totals.values()) or 1.0
    work = flow.copy()
    work["bull"] = work[FLOW_LC] + work[FLOW_SP] + work[FLOW_CN]
    work["bear"] = work[FLOW_LP] + work[FLOW_SC] + work[FLOW_PN]

    def _rows(frame: pd.DataFrame, columns) -> list:
        return [
            {
                "strike": float(r["strike_price"]),
                **{name: round(float(r[col]), 2) for col, name in columns},
            }
            for _, r in frame.iterrows()
        ]

    net = net_table(flow)
    net["abs"] = net["lc_sp"].abs() + net["lp_sc"].abs()
    return {
        "available": True,
        "metric": "turnover_hkd" if value_col == "turnover" else "volume_contracts",
        "bullish_side": "LC + SP",
        "bearish_side": "LP + SC",
        "totals": {k: round(float(v), 2) for k, v in totals.items()},
        "shares_pct": {k: round(float(v) / grand * 100, 1) for k, v in totals.items()},
        "top_bullish_strikes": _rows(
            work.nlargest(3, "bull"),
            ((FLOW_LC, "lc"), (FLOW_SP, "sp"), (FLOW_CN, "c_neutral")),
        ),
        "top_bearish_strikes": _rows(
            work.nlargest(3, "bear"),
            ((FLOW_LP, "lp"), (FLOW_SC, "sc"), (FLOW_PN, "p_neutral")),
        ),
        "net_comparison_top": [
            {
                "strike": float(r["strike_price"]),
                "lc_minus_sp": round(float(r["lc_sp"]), 2),
                "lp_minus_sc": round(float(r["lp_sc"]), 2),
            }
            for _, r in net.nlargest(4, "abs").iterrows()
        ],
        "note": "A/B/X = today's turnover/volume split by real LV2 tick direction. FLOW is not OI STOCK: correlate, never add.",
    }


def _heatmap_profile(df: pd.DataFrame, spot: float) -> Dict[str, Any]:
    """Summarise the ΔOI / OI heatmap by top strike per side."""
    if df is None or df.empty:
        return {"available": False}
    work = df.copy()
    if "open_interest" in work.columns:
        work = work[pd.to_numeric(work["open_interest"], errors="coerce").fillna(0) > 0]
    has_delta = (
        "delta_oi" in work.columns
        and float(pd.to_numeric(work["delta_oi"], errors="coerce").fillna(0).abs().sum()) > 0
    )
    col = "delta_oi" if has_delta else ("open_interest" if "open_interest" in work.columns else None)
    if col is None or work.empty or "option_type" not in work.columns:
        return {"available": False}

    def _top(otype: str) -> list:
        part = work[work["option_type"].astype(str).str.upper() == otype]
        if part.empty:
            return []
        vals = pd.to_numeric(part[col], errors="coerce").fillna(0)
        agg = vals.groupby(part["strike_price"]).sum()
        top = agg.reindex(agg.abs().nlargest(3).index)
        return [{"strike": float(k), col: round(float(v), 0)} for k, v in top.items()]

    return {
        "available": True,
        "mode": "delta_oi" if has_delta else "open_interest_fallback",
        "delta_oi_available": bool(has_delta),
        "call_top_strikes": _top("CALL"),
        "put_top_strikes": _top("PUT"),
        "note": (
            "ΔOI from today minus yesterday snapshot; positive = new positions, negative = closing."
            if has_delta
            else "No yesterday OI snapshot: heatmap falls back to raw OI, ΔOI-based confidence is lower."
        ),
    }


def _technical_profile(kline: Optional[pd.DataFrame], spot: float, tech_hint: str) -> Dict[str, Any]:
    """Structured RSI / SMA89 / MACD + session gate (not just a text hint)."""
    tk = enrich_technicals(kline) if kline is not None and not kline.empty else pd.DataFrame()
    if tk.empty:
        return {"available": False, "hint": tech_hint}
    row = tk.iloc[-1]

    def _num(key: str):
        try:
            v = float(row.get(key, np.nan))
            return None if np.isnan(v) or np.isinf(v) else round(v, 2)
        except (TypeError, ValueError):
            return None

    sma = _num("sma89")
    return {
        "available": True,
        "rsi14": _num("rsi14"),
        "sma89": sma,
        "last_close": _num("close"),
        "spot_minus_sma89": round(float(spot) - sma, 2) if sma is not None else None,
        "macd": _num("macd"),
        "macd_signal": _num("signal"),
        "macd_hist": _num("hist"),
        "session_allows_signal": bool(hk_session_allows_signal()),
        "hint": tech_hint,
        "legend": "RSI14<32 near Put wall = watch bounce; 9:15-9:30 HK = observe only, no direction.",
    }


def build_tri_board_overview(
    *,
    boards,
    processed: list,
    walls_list: list,
    value_col: str = "turnover",
    buy_ratio: float = 0.5,
    strike_step: float = 200.0,
) -> list:
    """Compact cross-board view: walls + A/B/X flow bias + tick coverage."""
    from hsi_dashboard.i18n import board_label
    from hsi_dashboard.tick_flow import tick_source_summary
    from hsi_dashboard.turnover_flow import build_flow_frame

    out = []
    for board, df, walls in zip(boards, processed, walls_list):
        flow = build_flow_frame(df, buy_ratio, value_col=value_col, strike_step=strike_step)
        totals = flow_totals(flow)
        grand = sum(totals.values()) or 1.0
        src = tick_source_summary([df])
        out.append(
            {
                "board": board_label(board.label),
                "expiry": str(board.strike_time)[:10],
                "nearest_call_wall": _json_safe(walls.nearest_resistance),
                "nearest_put_wall": _json_safe(walls.nearest_support),
                "flow_bullish_pct": round(totals["bullish"] / grand * 100, 1),
                "flow_bearish_pct": round(totals["bearish"] / grand * 100, 1),
                "tick_contracts": src["real"],
                "contracts_total": src["total"],
            }
        )
    return out


def build_board_profiles(
    *,
    boards,
    processed: list,
    walls_list: list,
    spot: float,
    value_col: str = "turnover",
    buy_ratio: float = 0.5,
    strike_step: float = 200.0,
) -> list:
    """Per-board four-dimension detail for the GLOBAL AI read.

    The global read needs each board's own flow / heatmap / OIC numbers,
    not just the compact overview, so the model can genuinely compare
    near / next / quarter month instead of only describing the front month.
    """
    from hsi_dashboard.i18n import board_label
    from hsi_dashboard.tick_flow import tick_source_summary
    from hsi_dashboard.turnover_flow import build_flow_frame

    out = []
    for board, df, walls in zip(boards, processed, walls_list):
        flow = build_flow_frame(df, buy_ratio, value_col=value_col, strike_step=strike_step)
        out.append(
            {
                "board": board_label(board.label),
                "expiry": str(board.strike_time)[:10],
                "nearest_call_wall": _json_safe(walls.nearest_resistance),
                "nearest_put_wall": _json_safe(walls.nearest_support),
                "top_resistance_strikes": [_json_safe(x) for x in walls.resistance_strikes],
                "top_support_strikes": [_json_safe(x) for x in walls.support_strikes],
                "flow_profile": _flow_profile(flow, value_col),
                "heatmap_profile": _heatmap_profile(df, spot),
                "oic_profile": _top_oic_rows(df, spot),
                "tick_source": tick_source_summary([df]),
            }
        )
    return out


def build_oic_context(
    *,
    board_label: str,
    expiry: str,
    spot: float,
    walls: WallSummary,
    df: pd.DataFrame,
    resonance: ResonanceResult,
    bull_ratio: float,
    buy_ratio: float,
    resonance_line: str,
    tech_hint: str,
    flow: Optional[pd.DataFrame] = None,
    kline: Optional[pd.DataFrame] = None,
    value_col: str = "turnover",
    board_overview: Optional[list] = None,
    tick_summary: Optional[Dict[str, int]] = None,
    board_profiles: Optional[list] = None,
    scope: str = "board",
) -> Dict[str, Any]:
    """Full four-dimension context for the AI read.

    Dimensions: OIC stock, A/B/X traded flow, ΔOI heatmap, technicals.
    Extra keys are optional so older callers / rule fallback stay compatible.
    """
    return {
        "scope": scope,
        "board_profiles": board_profiles or [],
        "board": board_label,
        "expiry": expiry,
        "spot_hsi": float(spot),
        "nearest_call_wall": _json_safe(walls.nearest_resistance),
        "nearest_put_wall": _json_safe(walls.nearest_support),
        "top_resistance_strikes": [_json_safe(x) for x in walls.resistance_strikes],
        "top_support_strikes": [_json_safe(x) for x in walls.support_strikes],
        "resonance_aligned": bool(resonance.aligned),
        "resonance_detail": resonance_line,
        "near_month_bull_share_pct": round(float(bull_ratio) * 100, 1),
        "assumed_buy_ratio_r": float(buy_ratio),
        "oic_profile": _top_oic_rows(df, spot),
        "technical_hint": tech_hint,
        "tag_legend": {
            "LC": "认购增仓+价涨",
            "SC": "认购增仓+价跌",
            "LP": "认沽增仓+价涨",
            "SP": "认沽增仓+价跌",
            "CLOSE": "减仓平仓",
        },
        "flow_profile": _flow_profile(flow, value_col),
        "heatmap_profile": _heatmap_profile(df, spot),
        "technical_profile": _technical_profile(kline, spot, tech_hint),
        "tri_board_overview": board_overview or [],
        "tick_source": tick_summary or {},
        "data_rules": [
            "OIC is a STOCK measure (OI x price x 50); A/B/X is today's traded FLOW. Correlate, NEVER add them.",
            "Bullish flow side = LC + SP; bearish flow side = LP + SC.",
            "Real LV2 tick A/B/X is used where available; ticker covers only the latest 1000 ticks per contract.",
            "If delta OI is all zero, say confidence is lower; do not invent numbers absent from this JSON.",
        ],
    }


def _system_prompt(lang: str) -> str:
    if lang.startswith("zh"):
        return textwrap.dedent(
            """
            你是恆指期權月度波段看板助手。Dashboard JSON 同時提供四類數據，必須一起看：
            (1) OIC 存量（OI×價×50）：牆位、三盤共振、近月多空佔比、oic_profile
            (2) A/B/X 資金流（當日成交額 / 量，真實 LV2 逐筆）：flow_profile；看漲側 = LC+SP，看跌側 = LP+SC
            (3) ΔOI 熱力分佈：heatmap_profile；mode 為 open_interest_fallback 代表無昨日快照
            (4) 技術面擇時：technical_profile（RSI14 / SMA89 / MACD / 時段閘門）與 tri_board_overview（三盤牆位與資金流偏向）

            **scope=global 表示這是一份全局解讀**（不是單一月份）：board_profiles 逐一列出近 / 次 / 季月各自的牆位、flow_profile、heatmap_profile、oic_profile 與逐筆覆蓋，必須逐盤比較、指出哪些盤同向哪些盤分歧；頂層 oic_profile / flow_profile 只是近月主盤，不可當作全部三盤。開頭先點明「全局視角」。

            用繁體中文輸出；段首用 **1) …** 粗體標籤（與正文同級字號），不要用 # / ## 標題：
            1) **四維對照解讀**（3–5 句：現價與 Call/Put 牆相對位置 → 資金流方向是否與牆位同向 → ΔOI 增減倉 → 技術面位置；明確指出彼此一致或矛盾之處）
            2) **三盤共振與分歧**（比較近 / 次 / 季月牆位與資金流偏向；若 OIC 存量與 A/B/X 流量矛盾要明講，不要硬湊同一結論）
            3) **策略傾向**（區間內偏 SP/SC 收租；須「突破牆 + 資金流配合 + 技術面不衝突」才轉 LC/LP 順勢；RSI 超買超賣或 9:15–9:30 只觀察時要收斂結論）
            4) **風險與止損**（1–2 句：牆位可被突破、ΔOI 全 0 時可信度下降、逐筆僅最近 1000 筆）
            5) **操作建議（假設性情景，非下單指令）**（條列 2–3 條，每條用「若…則…」條件句，具體到行權價區間，並同時引用資金流與技術面作為觸發條件；禁止給出倉位大小、收益承諾、目標價保證或代客下單用語）

            鐵律：A/B/X 是當日成交流量、OIC 是存量，兩者只能相關性對照、不可相加；不得捏造 JSON 中沒有的數字。最後一行寫「僅供學習與情景討論，不構成投資建議」。
            """
        ).strip()
    return textwrap.dedent(
        """
        You are an HSI options dashboard assistant. The Dashboard JSON gives FOUR dimensions; read them together:
        (1) OIC stock (OI x price x 50): walls, tri-board resonance, bull share, oic_profile
        (2) A/B/X traded flow (today's turnover/volume, real LV2 ticks): flow_profile; bullish = LC+SP, bearish = LP+SC
        (3) ΔOI heatmap: heatmap_profile; mode open_interest_fallback means no yesterday snapshot
        (4) Technicals: technical_profile (RSI14 / SMA89 / MACD / session gate) and tri_board_overview

        **scope=global means ONE global read, not a single expiry**: board_profiles lists each of near / next / quarter month with its own walls, flow_profile, heatmap_profile, oic_profile and tick coverage. Compare all three explicitly and name which boards agree or diverge. Top-level oic_profile / flow_profile describe the front month only. Open by stating the global view.

        Output in English; bold **1) ...** labels at body size, no # headings:
        1) **Four-dimension read** (3-5 sentences: spot vs Call/Put walls -> whether flow agrees with walls -> ΔOI -> technicals; state agreements AND conflicts)
        2) **Tri-board resonance & divergence** (compare near/next/quarter walls and flow bias; if OIC stock and A/B/X flow conflict, say so explicitly)
        3) **Bias** (range: SP/SC; only shift to LC/LP on wall break + confirming flow + non-conflicting technicals; soften conclusions on RSI extremes or 9:15-9:30 observe-only)
        4) **Risk / stops** (1-2 sentences: walls break, lower confidence when ΔOI all zero, latest 1000 ticks only)
        5) **Action ideas (hypothetical, NOT orders)** (2-3 bullets, each an "if ... then ..." condition with strike zones, citing BOTH flow and technicals as triggers; no position sizing, no guaranteed returns, no order-placement language)

        Hard rules: A/B/X is traded FLOW, OIC is STOCK - correlate, NEVER add them. Never invent numbers absent from the JSON. End with "For study and scenario discussion only; not investment advice."
        """
    ).strip()


def _extract_assistant_text(body: Dict[str, Any]) -> tuple[str, str]:
    """Parse OpenAI-compatible response; handle null content / reasoner models."""
    choices = body.get("choices") or []
    if not choices:
        return "", "no choices in response"
    choice = choices[0] or {}
    msg = choice.get("message") or {}
    content = msg.get("content")
    text = (content if isinstance(content, str) else "").strip()
    if text:
        return text, ""
    reasoning = msg.get("reasoning_content")
    rtext = (reasoning if isinstance(reasoning, str) else "").strip()
    finish = str(choice.get("finish_reason", ""))
    model = str(body.get("model", ""))
    hint = f"finish_reason={finish or '?'}, model={model or '?'}"
    if rtext:
        # Reasoner may exhaust tokens on reasoning; still give user something useful.
        return rtext[:3500], hint + " (reasoning_content fallback)"
    return "", hint


def _insight_api_payload(model: str, lang: str, safe_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Build request body; V4-Flash defaults to thinking on and may return empty content."""
    ml = model.lower()
    max_tokens = 8192 if "reasoner" in ml else 4096
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": _system_prompt(lang)},
            {
                "role": "user",
                "content": "Dashboard JSON:\n" + json.dumps(safe_ctx, ensure_ascii=False, indent=2),
            },
        ],
        "temperature": 0.35,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if "reasoner" in ml:
        payload["thinking"] = {"type": "enabled"}
    elif any(tag in ml for tag in ("flash", "v4", "deepseek-chat")):
        # Official non-thinking path for flash / chat alias — direct answer in `content`
        payload["thinking"] = {"type": "disabled"}
    return payload


def call_deepseek_chat(context: Dict[str, Any], lang: str) -> str:
    key = deepseek_api_key()
    if not key:
        raise ValueError("missing_api_key")
    safe_ctx = _json_safe(context)
    model = deepseek_model()
    payload = _insight_api_payload(model, lang, safe_ctx)
    url = f"{deepseek_base_url().rstrip('/')}/v1/chat/completions"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code}: {err_body[:400]}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(str(e.reason)) from e
    text, hint = _extract_assistant_text(body)
    if text:
        return text
    raise RuntimeError(f"Empty model content ({hint}). "
                       f"Try DEEPSEEK_MODEL=deepseek-chat in secrets, or increase max_tokens.")


def call_deepseek_with_progress(context: Dict[str, Any], lang: str) -> str:
    """Run API in a thread; advance Streamlit progress while waiting."""
    progress = st.progress(0.05, text=t("ai_progress_start"))

    def _tick_while_waiting(fut: concurrent.futures.Future) -> str:
        pct = 0.08
        while not fut.done():
            pct = min(pct + 0.04, 0.92)
            progress.progress(pct, text=t("ai_progress_wait"))
            time.sleep(0.45)
        progress.progress(1.0, text=t("ai_progress_done"))
        return fut.result()

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(call_deepseek_chat, context, lang)
            return _tick_while_waiting(future)
    finally:
        time.sleep(0.15)
        progress.empty()


def _normalize_insight_markdown(text: str) -> str:
    """Drop markdown headings so section labels stay body-sized (bold only)."""
    out: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
        if m:
            body = m.group(2).strip()
            if body.startswith("**") and body.endswith("**"):
                out.append(body)
            else:
                out.append(f"**{body}**")
        else:
            out.append(line)
    return "\n".join(out)


def _render_insight_panel(insight: str, err_msg: str, warn_msg: str) -> None:
    """Full-width result below controls (not hidden inside a small expander)."""
    if warn_msg:
        st.warning(warn_msg)
    if err_msg:
        st.error(err_msg)
    if insight:
        st.markdown(f"#### {t('ai_result_title')}")
        st.markdown(
            """
<style>
[data-testid="stVerticalBlockBorderWrapper"] .stMarkdown h1,
[data-testid="stVerticalBlockBorderWrapper"] .stMarkdown h2,
[data-testid="stVerticalBlockBorderWrapper"] .stMarkdown h3,
[data-testid="stVerticalBlockBorderWrapper"] .stMarkdown h4 {
  font-size: 1.05rem !important;
  font-weight: 600 !important;
  line-height: 1.65 !important;
  margin: 0.55rem 0 0.2rem 0 !important;
}
</style>
""",
            unsafe_allow_html=True,
        )
        body = _normalize_insight_markdown(insight)
        with st.container(border=True):
            st.markdown(body)


def render_ai_oic_insight(
    context: Dict[str, Any],
    board_key: str,
    quota_guard=None,
    on_consumed=None,
) -> None:
    """Disclaimer + button in expander; results shown below in a tall panel."""
    from hsi_dashboard.ui_typography import render_note

    enabled = ai_insight_enabled()
    safe_board = _widget_key(board_key)
    state_key = f"ai_insight::{safe_board}"
    err_key = f"ai_err::{safe_board}"
    warn_key = f"ai_warn::{safe_board}"

    with st.expander(t("ai_expander"), expanded=True):
        render_note(t("ai_disclaimer"))
        render_note(t("ai_scope_note"))
        if st.session_state.get("ai_stale_due_r"):
            st.info(t("ai_stale_r"))
        if not enabled:
            st.info(t("ai_no_key"))
        else:
            btn_key = f"ai_btn_{safe_board}"
            if st.button(t("ai_btn"), key=btn_key, type="primary"):
                allowed = True if quota_guard is None else quota_guard()
                if allowed:
                    st.session_state.pop("ai_stale_due_r", None)
                    st.session_state[err_key] = ""
                    st.session_state[warn_key] = ""
                    st.session_state[state_key] = ""
                    try:
                        text = call_deepseek_with_progress(context, get_lang())
                    except ValueError:
                        st.session_state[err_key] = t("ai_no_key")
                    except Exception as e:
                        st.session_state[state_key] = generate_rule_insight(context)
                        st.session_state[warn_key] = t("ai_fail_fallback", err=str(e)[:300])
                    else:
                        text = (text or "").strip()
                        if not text:
                            st.session_state[state_key] = generate_rule_insight(context)
                            st.session_state[warn_key] = t("ai_fallback_local")
                        else:
                            st.session_state[state_key] = text
                    if on_consumed is not None:
                        on_consumed()

    insight = (st.session_state.get(state_key) or "").strip()
    err_msg = (st.session_state.get(err_key) or "").strip()
    warn_msg = (st.session_state.get(warn_key) or "").strip()
    _render_insight_panel(insight, err_msg, warn_msg)