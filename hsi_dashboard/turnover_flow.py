"""Turnover-by-strike direction distribution (A/B/X flow).

OIC (OI x last x 50) is a *stock* measure and is two-sided by nature. This
module adds a *flow* view: split each contract's turnover / volume into
LC / SP / LP / SC using aggressive buy / sell / neutral (A/B/X), then group
by strike so the daily option trading activity is visible.

Two data sources are supported:

* ``proxy`` (default, no LV2 needed): price change vs previous close is used
  as a proxy for the aggressive side, modulated by the sidebar buy ratio ``r``.
* ``tick`` (requires HK option LV2): if the DataFrame carries ``a_pct`` /
  ``b_pct`` / ``x_pct`` columns, those real A/B/X percentages are used instead.

No trading signal is produced here - this is a data visualisation only.
"""

from __future__ import annotations

from typing import Dict, Iterable, Optional, Tuple

import pandas as pd
import plotly.graph_objects as go

from .ui_typography import apply_plotly_layout_defaults

FLOW_LC = "LC"
FLOW_SP = "SP"
FLOW_LP = "LP"
FLOW_SC = "SC"
FLOW_CN = "C_NEUTRAL"
FLOW_PN = "P_NEUTRAL"

ALL_FLOWS: Tuple[str, ...] = (FLOW_LC, FLOW_SP, FLOW_LP, FLOW_SC, FLOW_CN, FLOW_PN)
POSITIVE_FLOWS: Tuple[str, ...] = (FLOW_LC, FLOW_SP, FLOW_CN)
NEGATIVE_FLOWS: Tuple[str, ...] = (FLOW_PN, FLOW_LP, FLOW_SC)

# Colours aligned with the reference dashboard: blue/red above, pink/teal below.
FLOW_COLORS: Dict[str, str] = {
    FLOW_LC: "#2f5597",
    FLOW_SP: "#d64b4b",
    FLOW_LP: "#e88ab0",
    FLOW_SC: "#2fb3a8",
    FLOW_CN: "#9fd6a0",
    FLOW_PN: "#3f8f5f",
}


def _safe_float(value) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if pd.isna(out) else out


def _price_change(row: pd.Series) -> float:
    """Contract price change vs previous close; falls back to last price."""
    last = _safe_float(row.get("last_price"))
    prev = _safe_float(row.get("prev_close_price"))
    if prev <= 0:
        return 0.0
    if "price_chg" in row and pd.notna(row.get("price_chg")):
        return _safe_float(row.get("price_chg"))
    return last - prev


def _tick_shares(row: pd.Series, value_col: str) -> Optional[Tuple[float, float, float]]:
    """Read real A/B/X shares for the chosen metric, or None if unavailable.

    Tick columns are added as NaN for contracts without a usable sample, so we
    must validate the *values* (not just the column names) before using them.
    """
    if value_col == "volume":
        keys = ("a_vol_pct", "b_vol_pct", "x_vol_pct")
    else:
        keys = ("a_pct", "b_pct", "x_pct")
    if not all(k in row.index for k in keys):
        return None
    a = max(_safe_float(row.get(keys[0])), 0.0)
    b = max(_safe_float(row.get(keys[1])), 0.0)
    x = max(_safe_float(row.get(keys[2])), 0.0)
    total = a + b + x
    if total <= 0:
        return None
    return a / total, b / total, x / total


def classify_weights(row: pd.Series, buy_ratio: float, value_col: str = "turnover") -> Dict[str, float]:
    """Return flow-bucket weights (sum = 1) for one contract row.

    Real tick A/B/X shares win when present. Otherwise derive a buy/sell split
    from the contract price direction and the sidebar ``r`` (proxy mode).
    """
    shares = _tick_shares(row, value_col)
    if shares is not None:
        a, b, x = shares
    else:
        r = min(max(_safe_float(buy_ratio), 0.0), 1.0)
        chg = _price_change(row)
        if chg > 0:
            a, b, x = 0.5 + 0.5 * r, 0.5 - 0.5 * r, 0.0
        elif chg < 0:
            a, b, x = 0.5 - 0.5 * r, 0.5 + 0.5 * r, 0.0
        else:
            a, b, x = 0.0, 0.0, 1.0

    option_type = str(row.get("option_type", "")).upper()
    if option_type == "CALL":
        return {FLOW_LC: a, FLOW_SC: b, FLOW_CN: x}
    if option_type == "PUT":
        return {FLOW_LP: a, FLOW_SP: b, FLOW_PN: x}
    return {}


def build_flow_frame(
    df: pd.DataFrame,
    buy_ratio: float,
    *,
    value_col: str = "turnover",
    strike_step: float = 200.0,
) -> pd.DataFrame:
    """Aggregate one board's contracts into strike buckets with flow columns.

    Returned columns: ``strike_price`` (bucket lower edge) plus every key in
    ``ALL_FLOWS``. Values are in ``value_col`` units (HKD for turnover).
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=["strike_price", *ALL_FLOWS])

    work = df.copy().reset_index(drop=True)
    if "price_chg" not in work.columns:
        work["price_chg"] = work.apply(_price_change, axis=1)
    values = pd.to_numeric(work.get(value_col), errors="coerce").fillna(0.0)

    for flow in ALL_FLOWS:
        work[flow] = 0.0
    for pos, (_, row) in enumerate(work.iterrows()):
        amount = _safe_float(values.iloc[pos])
        for flow, weight in classify_weights(row, buy_ratio, value_col=value_col).items():
            work.at[pos, flow] = amount * weight

    step = float(strike_step) if strike_step else 200.0
    strikes = pd.to_numeric(work.get("strike_price"), errors="coerce").fillna(0.0)
    work["strike_price"] = (strikes // step) * step
    return work.groupby("strike_price", as_index=False)[list(ALL_FLOWS)].sum()


def net_table(flow: pd.DataFrame) -> pd.DataFrame:
    """Build the LC-SP / LP-SC net comparison (the friend's table 1)."""
    if flow is None or flow.empty:
        return pd.DataFrame(columns=["strike_price", "lc_sp", "lp_sc"])
    out = flow[["strike_price"]].copy()
    out["lc_sp"] = flow[FLOW_LC] - flow[FLOW_SP]
    out["lp_sc"] = flow[FLOW_LP] - flow[FLOW_SC]
    return out.sort_values("strike_price").reset_index(drop=True)


def flow_totals(flow: pd.DataFrame) -> Dict[str, float]:
    """Bullish / bearish totals for the caption line."""
    if flow is None or flow.empty:
        return {"bullish": 0.0, "bearish": 0.0, "neutral": 0.0}
    return {
        "bullish": float(flow[FLOW_LC].sum() + flow[FLOW_SP].sum()),
        "bearish": float(flow[FLOW_LP].sum() + flow[FLOW_SC].sum()),
        "neutral": float(flow[FLOW_CN].sum() + flow[FLOW_PN].sum()),
    }


def turnover_flow_chart(
    flow: pd.DataFrame,
    title: str,
    labels: Dict[str, str],
    *,
    value_axis: str = "",
    height: int = 420,
) -> go.Figure:
    """Diverging stacked bars: bullish (LC/SP) up, bearish (LP/SC) down."""
    fig = go.Figure()
    if flow is not None and not flow.empty:
        x = flow["strike_price"].tolist()
        for flow_key in POSITIVE_FLOWS:
            fig.add_bar(
                x=x,
                y=flow[flow_key].tolist(),
                name=labels.get(flow_key, flow_key),
                marker_color=FLOW_COLORS[flow_key],
                hovertemplate="%{x:,.0f}<br>" + labels.get(flow_key, flow_key) + ": %{y:,.0f}<extra></extra>",
            )
        for flow_key in NEGATIVE_FLOWS:
            fig.add_bar(
                x=x,
                y=(-flow[flow_key]).tolist(),
                name=labels.get(flow_key, flow_key),
                marker_color=FLOW_COLORS[flow_key],
                hovertemplate="%{x:,.0f}<br>" + labels.get(flow_key, flow_key) + ": %{y:,.0f}<extra></extra>",
            )

    apply_plotly_layout_defaults(
        fig,
        title=title,
        barmode="relative",
        height=height,
        xaxis_title=labels.get("strike", "Strike"),
        yaxis_title=value_axis,
        margin=dict(l=64, r=24, t=64, b=132),
        legend=dict(
            orientation="h",
            xref="paper",
            x=0,
            xanchor="left",
            yref="container",
            y=0.02,
            yanchor="bottom",
        ),
        hovermode="x unified",
    )
    fig.update_xaxes(tickangle=-35, tickformat=",", dtick=200, showgrid=False)
    fig.update_yaxes(tickformat=",.0f", zeroline=True, zerolinewidth=1, zerolinecolor="#8c8c8c")
    return fig
