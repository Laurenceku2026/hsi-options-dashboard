from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from .config import CONTRACT_MULTIPLIER, RESONANCE_STRIKE_TOLERANCE


@dataclass
class WallSummary:
    resistance_strikes: List[float]
    support_strikes: List[float]
    nearest_resistance: Optional[float]
    nearest_support: Optional[float]


def attach_oi_delta(df: pd.DataFrame, prev_oi_by_code: Optional[Dict[str, float]]) -> pd.DataFrame:
    out = df.copy()
    if prev_oi_by_code:
        prev = out["code"].map(lambda c: prev_oi_by_code.get(c))
        out["delta_oi"] = out["open_interest"] - prev.fillna(out["open_interest"])
    else:
        out["delta_oi"] = 0.0
    prev_close = out["prev_close_price"] if "prev_close_price" in out.columns else out["last_price"]
    out["price_chg"] = out["last_price"] - prev_close
    return out


def compute_oic_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["oic_hkd"] = out["open_interest"] * out["last_price"] * CONTRACT_MULTIPLIER
    out["oic_chg_hkd"] = out["delta_oi"] * out["last_price"] * CONTRACT_MULTIPLIER
    out["delta_money_strike"] = out["delta_oi"] * CONTRACT_MULTIPLIER * out["strike_price"]
    return out


def label_flow_simple(row: pd.Series) -> str:
    d_oi = row["delta_oi"]
    if d_oi == 0:
        return "—"
    if d_oi < 0:
        return "CLOSE"
    up = row["price_chg"] > 0
    if row["option_type"] == "CALL":
        return "LC" if up else "SC"
    return "SP" if not up else "LP"


def label_flow_full(row: pd.Series, buy_ratio: float = 0.5) -> str:
    """Document formula with assumed主动买占比 r (no tick data)."""
    d_oi = row["delta_oi"]
    if d_oi == 0:
        return "—"
    r = min(max(buy_ratio, 0.0), 1.0)
    dm = abs(row["delta_money_strike"])
    if d_oi > 0:
        if row["option_type"] == "CALL":
            return f"LC+SC({r:.0%})" if r not in (0, 1) else ("LC" if r >= 0.5 else "SC")
        return f"LP+SP({r:.0%})" if r not in (0, 1) else ("LP" if r >= 0.5 else "SP")
    if row["option_type"] == "CALL":
        return "认购平空/平多"
    return "认沽平空/平多"


def find_walls(df: pd.DataFrame, spot: float, top_n: int = 3) -> WallSummary:
    work = df[df["open_interest"] > 0].copy()
    calls = work[(work["option_type"] == "CALL") & (work["strike_price"] > spot)].sort_values("oic_hkd", ascending=False)
    puts = work[(work["option_type"] == "PUT") & (work["strike_price"] < spot)].sort_values("oic_hkd", ascending=False)
    res = calls.head(top_n)["strike_price"].tolist()
    sup = puts.head(top_n)["strike_price"].tolist()
    near_res = min(res) if res else None
    near_sup = max(sup) if sup else None
    return WallSummary(res, sup, near_res, near_sup)


def walls_dataframe(df: pd.DataFrame, spot: float) -> pd.DataFrame:
    labeled = compute_oic_columns(attach_oi_delta(df, None)) if "delta_oi" not in df.columns else df
    labeled = compute_oic_columns(labeled) if "oic_hkd" not in labeled.columns else labeled
    labeled["flow_tag"] = labeled.apply(label_flow_simple, axis=1)
    cols = [
        "code",
        "option_type",
        "strike_price",
        "last_price",
        "open_interest",
        "delta_oi",
        "oic_hkd",
        "oic_chg_hkd",
        "volume",
        "flow_tag",
    ]
    present = [c for c in cols if c in labeled.columns]
    return labeled[present].sort_values(["strike_price", "option_type"])


@dataclass
class ResonanceResult:
    aligned: bool
    message_key: str
    res_span: float = 0.0
    sup_span: float = 0.0
    tolerance: int = RESONANCE_STRIKE_TOLERANCE


def detect_resonance(wall_list: List[WallSummary]) -> ResonanceResult:
    tol = RESONANCE_STRIKE_TOLERANCE
    if len(wall_list) < 2:
        return ResonanceResult(False, "res_insufficient_data", tolerance=tol)
    res_centers = [np.mean(w.resistance_strikes) for w in wall_list if w.resistance_strikes]
    sup_centers = [np.mean(w.support_strikes) for w in wall_list if w.support_strikes]
    if len(res_centers) < 2 or len(sup_centers) < 2:
        return ResonanceResult(False, "res_insufficient_walls", tolerance=tol)
    res_span = max(res_centers) - min(res_centers)
    sup_span = max(sup_centers) - min(sup_centers)
    ok = res_span <= tol and sup_span <= tol
    return ResonanceResult(ok, "res_detail", res_span=res_span, sup_span=sup_span, tolerance=tol)


def bullish_bearish_score(df: pd.DataFrame, buy_ratio: float = 0.5) -> float:
    """Simplified 多空占比 using LC/SP vs SC/LP from ΔMoney × r weighting."""
    work = compute_oic_columns(attach_oi_delta(df, None)) if "delta_money_strike" not in df.columns else df
    bull = 0.0
    bear = 0.0
    r = buy_ratio
    for _, row in work.iterrows():
        dm = abs(row["delta_money_strike"])
        if row["delta_oi"] == 0 or dm == 0:
            continue
        if row["delta_oi"] > 0:
            if row["option_type"] == "CALL":
                bull += dm * r
                bear += dm * (1 - r)
            else:
                bear += dm * r
                bull += dm * (1 - r)
    total = bull + bear
    return bull / total if total else 0.5