from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    ema_fast = _ema(close, fast)
    ema_slow = _ema(close, slow)
    line = ema_fast - ema_slow
    sig = _ema(line, signal)
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def enrich_technicals(kline: pd.DataFrame) -> pd.DataFrame:
    if kline.empty or "close" not in kline.columns:
        return kline
    out = kline.copy()
    close = pd.to_numeric(out["close"], errors="coerce")
    out["sma89"] = close.rolling(89, min_periods=20).mean()
    out["rsi14"] = rsi(close)
    m = macd(close)
    for c in m.columns:
        out[c] = m[c]
    return out


def hk_session_allows_signal(now: Optional[datetime] = None) -> bool:
    t = now or datetime.now(ZoneInfo("Asia/Hong_Kong"))
    if t.weekday() >= 5:
        return True
    start = t.replace(hour=9, minute=15, second=0, microsecond=0)
    end = t.replace(hour=9, minute=30, second=0, microsecond=0)
    return not (start <= t < end)


def timing_hint(kline: pd.DataFrame, spot: float, nearest_support: Optional[float]) -> Dict[str, Any]:
    if kline.empty:
        return {"status_key": "status_no_kline", "detail_key": None, "detail_args": {}}
    row = enrich_technicals(kline).iloc[-1]
    rsi_v = float(row.get("rsi14", np.nan))
    hints: list[str] = []
    if nearest_support and abs(spot - nearest_support) <= 120 and rsi_v < 32:
        hints.append("hint_bounce")
    if not hk_session_allows_signal():
        return {"status_key": "status_opening", "detail_key": "hint_opening", "detail_args": {}}
    if hints:
        return {"status_key": "status_tech", "detail_key": hints[0], "detail_args": {}}
    diff = spot - float(row.get("sma89", spot))
    return {
        "status_key": "status_neutral",
        "detail_key": "hint_neutral",
        "detail_args": {"rsi": rsi_v, "diff": diff},
    }