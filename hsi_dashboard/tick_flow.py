"""Real A/B/X shares from Futu tick-by-tick data (HK option LV2 required).

A = aggressive BUY, B = aggressive SELL, X = neutral. ``get_rt_ticker`` returns
the most recent ticks (up to ``num``) with ``ticker_direction``. We aggregate
each contract's ticks by direction, weighted by turnover and by volume, then
store the resulting shares on the chain DataFrame:

    a_pct / b_pct / x_pct        turnover-weighted (for the turnover chart)
    a_vol_pct / b_vol_pct / x_vol_pct   volume-weighted (for the volume chart)

``turnover_flow`` picks these columns up automatically when present; contracts
without a usable tick sample keep NaN and fall back to the price+r proxy.

A/B/X describe *today's traded volume/turnover only* — never position
closing — so this complements (and must not be added to) OIC stock.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import pandas as pd

PCT_COLS: Tuple[str, ...] = (
    "a_pct",
    "b_pct",
    "x_pct",
    "a_vol_pct",
    "b_vol_pct",
    "x_vol_pct",
    "tick_sample",
)


def _safe_float(value) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if pd.isna(out) else out


def _direction_sum(ticks: pd.DataFrame, direction: str, weight_col: str) -> float:
    """Sum ``weight_col`` for ticks whose ticker_direction equals ``direction``."""
    if "ticker_direction" not in ticks.columns:
        return 0.0
    if weight_col not in ticks.columns:
        weights = pd.Series(1.0, index=ticks.index)
    else:
        weights = pd.to_numeric(ticks[weight_col], errors="coerce").fillna(0.0)
    mask = ticks["ticker_direction"].astype(str).str.upper() == direction
    return float(weights[mask].sum())


def _abx_shares(ticks: pd.DataFrame, weight_col: str) -> Optional[Dict[str, float]]:
    """Return A/B/X shares weighted by ``weight_col``, or None if empty."""
    if ticks is None or ticks.empty:
        return None
    if weight_col in ticks.columns:
        weights = pd.to_numeric(ticks[weight_col], errors="coerce").fillna(0.0)
    else:
        weights = pd.Series(1.0, index=ticks.index)
    total = float(weights.sum())
    if total <= 0:
        return None
    a = _direction_sum(ticks, "BUY", weight_col)
    b = _direction_sum(ticks, "SELL", weight_col)
    x = _direction_sum(ticks, "NEUTRAL", weight_col)
    # Any unrecognised direction is folded into neutral so shares sum to 1.
    x += total - a - b - x
    return {
        "a": a / total,
        "b": b / total,
        "x": max(x / total, 0.0),
        "total": total,
    }


def attach_tick_abx(
    ctx,
    chains: List[pd.DataFrame],
    *,
    num: int = 1000,
    active_only: bool = True,
    max_contracts: int = 240,
) -> Tuple[int, int]:
    """Attach real A/B/X shares to each chain DataFrame in place.

    Returns ``(contracts_updated, contracts_active)``. Any failure is isolated
    per contract so a permission/quote hiccup never breaks the dashboard.
    """
    from futu import RET_OK, SubType

    updated = 0
    active_total = 0
    for chain in chains:
        if chain is None or chain.empty or "code" not in chain.columns:
            continue
        for col in PCT_COLS:
            if col not in chain.columns:
                chain[col] = float("nan") if col != "tick_sample" else 0

        work = chain.copy()
        if active_only and "turnover" in work.columns:
            work = work[pd.to_numeric(work["turnover"], errors="coerce").fillna(0.0) > 0]
        codes = [str(c) for c in work["code"].tolist() if c]
        codes = codes[:max_contracts]
        active_total += len(codes)
        if not codes:
            continue

        try:
            ret_sub, _ = ctx.subscribe(codes, [SubType.TICKER], subscribe_push=False)
        except Exception:
            ret_sub = -1
        if ret_sub != RET_OK:
            continue

        for code in codes:
            try:
                ret, ticks = ctx.get_rt_ticker(code, num=num)
            except Exception:
                continue
            if ret != RET_OK or ticks is None or ticks.empty:
                continue
            turn = _abx_shares(ticks, "turnover")
            vol = _abx_shares(ticks, "volume")
            if turn is None and vol is None:
                continue
            share = turn or vol
            idx = chain.index[chain["code"].astype(str) == code]
            if len(idx) == 0:
                continue
            i = idx[0]
            if turn:
                chain.at[i, "a_pct"] = turn["a"]
                chain.at[i, "b_pct"] = turn["b"]
                chain.at[i, "x_pct"] = turn["x"]
            if vol:
                chain.at[i, "a_vol_pct"] = vol["a"]
                chain.at[i, "b_vol_pct"] = vol["b"]
                chain.at[i, "x_vol_pct"] = vol["x"]
            chain.at[i, "tick_sample"] = int(len(ticks))
            updated += 1
    return updated, active_total


def tick_source_summary(chains: List[pd.DataFrame]) -> Dict[str, int]:
    """Count contracts with real tick A/B/X vs total, for UI source badge."""
    real = 0
    total = 0
    sample = 0
    for chain in chains or []:
        if chain is None or chain.empty or "a_pct" not in chain.columns:
            total += len(chain) if chain is not None else 0
            continue
        total += len(chain)
        mask = chain["a_pct"].notna()
        real += int(mask.sum())
        if "tick_sample" in chain.columns:
            sample += int(pd.to_numeric(chain.loc[mask, "tick_sample"], errors="coerce").fillna(0).sum())
    return {"real": real, "total": total, "tick_sample": sample}


def tick_coverage_state(summary: Dict[str, int]) -> Dict[str, object]:
    """Classify tick coverage for the sidebar ``r`` control.

    ``full``    - every contract has real tick A/B/X; ``r`` is inert and disabled.
    ``partial`` - some contracts fall back to the price change + ``r`` proxy.
    ``none``    - no tick samples at all; ``r`` is the only direction source.
    ``empty``   - no chain data loaded yet (first visit / before refresh).

    The mapping is pure so the UI state can be regression-tested without
    rendering Streamlit.
    """
    real = int(summary.get("real", 0) or 0)
    total = int(summary.get("total", 0) or 0)
    if total <= 0:
        return {"state": "empty", "real": 0, "total": 0, "missing": 0, "disabled": False}
    if real >= total:
        return {
            "state": "full",
            "real": real,
            "total": total,
            "missing": 0,
            "disabled": True,
        }
    if real <= 0:
        return {
            "state": "none",
            "real": 0,
            "total": total,
            "missing": total,
            "disabled": False,
        }
    return {
        "state": "partial",
        "real": real,
        "total": total,
        "missing": total - real,
        "disabled": False,
    }
