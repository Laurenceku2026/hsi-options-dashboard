"""A/B/X headline indicator cards for the live board.

Pure aggregation first (``compute``), Streamlit rendering second (``render``),
so the numbers can be unit-tested without a running app.  Everything here is
derived from data the dashboard already loads: contract-level A/B/X shares
(``contract_abx``) and the LC/SP/LP/SC flow buckets (``turnover_flow``).

A = aggressive BUY %, B = aggressive SELL %, X = neutral %, A+B+X = 100.
These describe *today's traded flow*, never open interest or position closing.
"""
from __future__ import annotations

from typing import Any, Dict

import pandas as pd
import streamlit as st

from .contract_abx import contract_abx_table
from .i18n import t
from .tick_flow import tick_source_summary
from .turnover_flow import ALL_FLOWS, build_flow_frame, flow_totals


def compute(
    df: pd.DataFrame,
    buy_ratio: float = 0.5,
    *,
    value_col: str = "turnover",
    strike_step: float = 200.0,
    flow: pd.DataFrame | None = None,
) -> Dict[str, Any]:
    """Return the five headline numbers plus the caption ingredients.

    ``flow`` lets callers that already built the six-bucket frame reuse it
    (AI insight context builds three boards at once), while keeping ONE
    implementation of every number shown on the indicator cards.
    """
    summary = tick_source_summary([df])
    empty = {
        "a": 0.0, "b": 0.0, "x": 0.0, "bullish": 0.0, "bearish": 0.0,
        "net": 0.0, "strength": 0.0, "top3": 0.0, "com": "—",
        "ratio": "—", "real": summary["real"], "total": summary["total"],
        "ready": False,
    }
    table = contract_abx_table(df, value_col=value_col, buy_ratio=buy_ratio)
    if flow is None:
        flow = build_flow_frame(df, buy_ratio, value_col=value_col, strike_step=strike_step)
    if table.empty:
        return empty

    weights = pd.to_numeric(table[value_col], errors="coerce").fillna(0.0).clip(lower=0.0)
    total_w = float(weights.sum())
    if total_w <= 0:
        return empty

    def _weighted(col: str) -> float:
        return float((pd.to_numeric(table[col], errors="coerce").fillna(0.0) * weights).sum() / total_w)

    a, b, x = _weighted("A"), _weighted("B"), _weighted("X")
    totals = flow_totals(flow)
    bull, bear = totals["bullish"], totals["bearish"]

    flow_total = flow[list(ALL_FLOWS)].abs().sum(axis=1)
    all_flow = float(flow_total.sum())
    top3 = float(flow_total.nlargest(3).sum() / all_flow * 100) if all_flow > 0 else 0.0

    com_groups: Dict[str, float] = {}
    for label, weight in zip(table["C Com"].astype(str), weights):
        com_groups[label] = com_groups.get(label, 0.0) + float(weight)
    com = max(com_groups, key=com_groups.get) if com_groups else "—"

    if bear > 0:
        ratio = f"{bull / bear:.2f}"
    elif bull > 0:
        ratio = "∞"
    else:
        ratio = "—"

    return {
        "a": a, "b": b, "x": x,
        "bullish": bull, "bearish": bear, "net": bull - bear,
        "strength": a / (a + b) if (a + b) > 0 else 0.0,
        "top3": top3, "com": com, "ratio": ratio,
        "real": summary["real"], "total": summary["total"],
        "ready": True,
    }


def render(
    df: pd.DataFrame,
    buy_ratio: float = 0.5,
    *,
    value_col: str = "turnover",
    strike_step: float = 200.0,
) -> None:
    """Five metric cards + one caption line with the remaining context."""
    m = compute(df, buy_ratio, value_col=value_col, strike_step=strike_step)
    st.markdown(f"**{t('abx_metrics_title')}**")
    if not m["ready"]:
        st.caption(t("abx_metrics_hint"))
        return
    cols = st.columns(5)
    cols[0].metric(t("abx_metric_a"), f"{m['a']:.1f}%")
    cols[1].metric(t("abx_metric_b"), f"{m['b']:.1f}%")
    cols[2].metric(t("abx_metric_x"), f"{m['x']:.1f}%")
    cols[3].metric(t("abx_metric_net"), f"{m['net']:,.0f}")
    cols[4].metric(t("abx_metric_strength"), f"{m['strength'] * 100:.1f}%")
    source = t("abx_source_tick") if m["real"] > 0 else t("abx_source_proxy")
    st.caption(
        t(
            "abx_metrics_caption",
            com=m["com"], top3=m["top3"], ratio=m["ratio"],
            real=m["real"], total=m["total"], source=source,
        )
    )
    st.caption(t("abx_metrics_hint"))
