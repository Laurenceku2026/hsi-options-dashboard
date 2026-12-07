"""Contract-level A/B/X sheet (the friend's hand-filled Excel format).

The original reference spreadsheet lists one row per option code, split into
CALL / PUT blocks, with columns::

    Call Code | Call N | A | B | X | C Com

where **A = aggressive BUY %**, **B = aggressive SELL %** (A + B + X = 100),
``N`` is the traded tick count, and ``C Com`` is the dominant direction code
plus the rounded share (e.g. ``LC83``, ``SC100``).

This maps exactly onto ``turnover_flow.classify_weights``::

    CALL -> {LC: a, SC: b, C_NEUTRAL: x}
    PUT  -> {LP: a, SP: b, P_NEUTRAL: x}

so real LV2 tick shares (or the price+r proxy) are reused as-is. This is a
*flow* view of today's trades only - never open interest or closing contracts.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

import pandas as pd

from .turnover_flow import (
    FLOW_CN,
    FLOW_LC,
    FLOW_LP,
    FLOW_PN,
    FLOW_SC,
    FLOW_SP,
    classify_weights,
)

COLUMNS: Tuple[str, ...] = (
    "code",
    "option_type",
    "strike_price",
    "N",
    "A",
    "B",
    "X",
    "C Com",
    "turnover",
    "volume",
    "source",
)

_LABEL_BY_FLOW: Dict[str, str] = {
    FLOW_LC: "LC",
    FLOW_SC: "SC",
    FLOW_LP: "LP",
    FLOW_SP: "SP",
    FLOW_CN: "NEUTRAL",
    FLOW_PN: "NEUTRAL",
}


def _safe_float(value) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if pd.isna(out) else out


def direction_label(row: pd.Series, buy_ratio: float, value_col: str = "turnover") -> Tuple[str, Dict[str, float]]:
    """Return ``(C Com label, flow weights)`` for a single contract row.

    The dominant bucket among A / B / X decides the code; the number is that
    bucket's share rounded to an integer percentage (SC100, LC83, ...).
    """
    weights = classify_weights(row, buy_ratio, value_col=value_col)
    if not weights:
        return "", {}
    flow, share = max(weights.items(), key=lambda kv: kv[1])
    code = _LABEL_BY_FLOW.get(flow, "")
    if code == "NEUTRAL" or share <= 0:
        return "NEUTRAL", weights
    return f"{code}{int(round(share * 100)):d}", weights


def contract_abx_table(
    df: pd.DataFrame,
    *,
    value_col: str = "turnover",
    buy_ratio: float = 0.5,
    active_only: bool = True,
) -> pd.DataFrame:
    """One row per contract with A/B/X percentages and the C Com label.

    ``A``/``B``/``X`` are 0-100 numbers. ``N`` is the real tick sample count
    when available, otherwise the day's volume. ``source`` is ``tick`` or
    ``proxy``. Rows are ordered CALL first, then PUT, each by strike.
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=list(COLUMNS))

    work = df.copy()
    if active_only and "turnover" in work.columns:
        work = work[pd.to_numeric(work["turnover"], errors="coerce").fillna(0.0) > 0]
    if work.empty:
        return pd.DataFrame(columns=list(COLUMNS))

    tick_key = "a_vol_pct" if value_col == "volume" else "a_pct"
    rows: List[dict] = []
    for _, row in work.iterrows():
        otype = str(row.get("option_type", "")).upper()
        if otype not in ("CALL", "PUT"):
            continue
        label, weights = direction_label(row, buy_ratio, value_col)
        if otype == "CALL":
            a, b, x = weights.get(FLOW_LC, 0.0), weights.get(FLOW_SC, 0.0), weights.get(FLOW_CN, 0.0)
        else:
            a, b, x = weights.get(FLOW_LP, 0.0), weights.get(FLOW_SP, 0.0), weights.get(FLOW_PN, 0.0)

        is_tick = tick_key in row.index and pd.notna(row.get(tick_key))
        n = _safe_float(row.get("tick_sample")) if is_tick else _safe_float(row.get("volume"))
        rows.append(
            {
                "code": str(row.get("code", "")),
                "option_type": otype,
                "strike_price": _safe_float(row.get("strike_price")),
                "N": int(n),
                "A": round(a * 100, 1),
                "B": round(b * 100, 1),
                "X": round(x * 100, 1),
                "C Com": label,
                "turnover": _safe_float(row.get("turnover")),
                "volume": _safe_float(row.get("volume")),
                "source": "tick" if is_tick else "proxy",
            }
        )

    out = pd.DataFrame(rows, columns=list(COLUMNS))
    if out.empty:
        return out
    out["_ord"] = out["option_type"].map({"CALL": 0, "PUT": 1}).fillna(2)
    out = out.sort_values(["_ord", "strike_price"]).drop(columns="_ord")
    return out.reset_index(drop=True)


def split_blocks(table: pd.DataFrame) -> List[Tuple[str, pd.DataFrame]]:
    """Return ``[("CALL", df), ("PUT", df)]`` blocks, skipping empty ones."""
    if table is None or table.empty:
        return []
    return [
        (otype, table[table["option_type"] == otype].drop(columns=["option_type"]).reset_index(drop=True))
        for otype in ("CALL", "PUT")
        if not table[table["option_type"] == otype].empty
    ]


def label_fill(label: str) -> str:
    """Hex fill for a C Com cell: bullish orange, bearish blue, neutral grey.

    Matches the reference spreadsheet (LC83 orange, SC100 blue).
    """
    text = str(label or "").upper()
    if text.startswith("LC") or text.startswith("SP"):
        return "F4B183"  # bullish side (LC / SP)
    if text.startswith("LP") or text.startswith("SC"):
        return "5B9BD5"  # bearish side (LP / SC)
    if text.startswith("NEUTRAL"):
        return "D9D9D9"
    return "FFFFFF"
