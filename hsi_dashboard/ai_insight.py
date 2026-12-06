from __future__ import annotations

import concurrent.futures
import json
import re
import textwrap
import time
import urllib.error
import urllib.request
from typing import Any, Dict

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
) -> Dict[str, Any]:
    return {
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
    }


def _system_prompt(lang: str) -> str:
    if lang.startswith("zh"):
        return textwrap.dedent(
            """
            你是恆指期權月度波段看板助手。根據 OIC 牆位、三盤共振、近月多空佔比與技術提示，用繁體中文輸出：
            段首請用 **1) 盤面解讀**、**2) 策略傾向**…（粗體與正文同級字號），不要使用 # / ## 標題。
            1) **盤面解讀**（2–4 句：現價與 Call/Put 牆相對位置、最大 OIC 堆積意味什麼）
            2) **策略傾向**（在區間內偏 SP/SC 收租，或突破牆後偏 LC/LP 順勢；勿捏造沒有的數據）
            3) **風險與止損**（1–2 句）
            4) **操作提示**（條列 2–3 條，具體到行權價區間，標註「假設性情景，非下單指令」）
            本看板無逐筆成交；ΔOI 若全為 0 請說明可信度下降。嚴禁保證收益、嚴禁代客下單用語。
            """
        ).strip()
    return textwrap.dedent(
        """
        You are an HSI options dashboard assistant. From OIC walls, resonance, bull share, and tech hints, output in English:
        1) **Read** (2–4 sentences)
        2) **Bias** (range: SP/SC vs breakout: LC/LP; no invented numbers)
        3) **Risk / stops** (1–2 sentences)
        4) **Action ideas** (2–3 bullets with strike zones; label as hypothetical, not orders)
        If ΔOI is all zero, note lower confidence. No guaranteed returns.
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


def render_ai_oic_insight(context: Dict[str, Any], board_key: str) -> None:
    """Disclaimer + button in expander; results shown below in a tall panel."""
    from hsi_dashboard.ui_typography import render_note

    enabled = ai_insight_enabled()
    safe_board = _widget_key(board_key)
    state_key = f"ai_insight::{safe_board}"
    err_key = f"ai_err::{safe_board}"
    warn_key = f"ai_warn::{safe_board}"

    insight = (st.session_state.get(state_key) or "").strip()
    err_msg = (st.session_state.get(err_key) or "").strip()
    warn_msg = (st.session_state.get(warn_key) or "").strip()

    with st.expander(t("ai_expander"), expanded=True):
        render_note(t("ai_disclaimer"))
        if not enabled:
            st.info(t("ai_no_key"))
        else:
            btn_key = f"ai_btn_{safe_board}"
            if st.button(t("ai_btn"), key=btn_key, type="primary"):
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

        insight = (st.session_state.get(state_key) or "").strip()
        err_msg = (st.session_state.get(err_key) or "").strip()
        warn_msg = (st.session_state.get(warn_key) or "").strip()

    _render_insight_panel(insight, err_msg, warn_msg)