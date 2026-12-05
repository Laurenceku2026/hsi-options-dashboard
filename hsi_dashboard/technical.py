from __future__ import annotations

from datetime import datetime
from typing import Dict, Optional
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
    """9:15–9:30 HK opening auction — observe only per spec."""
    t = now or datetime.now(ZoneInfo("Asia/Hong_Kong"))
    if t.weekday() >= 5:
        return True
    start = t.replace(hour=9, minute=15, second=0, microsecond=0)
    end = t.replace(hour=9, minute=30, second=0, microsecond=0)
    return not (start <= t < end)


def timing_hint(kline: pd.DataFrame, spot: float, nearest_support: Optional[float]) -> Dict[str, str]:
    if kline.empty:
        return {"status": "无K线", "detail": ""}
    row = enrich_technicals(kline).iloc[-1]
    rsi_v = float(row.get("rsi14", np.nan))
    hints = []
    if nearest_support and abs(spot - nearest_support) <= 120 and rsi_v < 32:
        hints.append("价格贴近 Put 墙且 RSI 超卖，可关注反弹机会（需自行设止损）。")
    if not hk_session_allows_signal():
        return {"status": "开盘博弈时段", "detail": "9:15–9:30 建议只观察，暂不出方向信号。"}
    if hints:
        return {"status": "技术提示", "detail": " ".join(hints)}
    return {"status": "中性", "detail": f"RSI14={rsi_v:.1f}，收盘相对 SMA89 {(spot - float(row.get('sma89', spot))):.0f} 点。"}