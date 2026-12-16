"""Performance statistics for an event-replay backtest.

All returns are computed on the daily marked-to-market equity curve, so open
positions are included (not just realised trade P&L).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Sequence, Tuple

TRADING_DAYS_PER_YEAR = 252


def _returns(equity: Sequence[Tuple[str, float]]) -> List[float]:
    out = []
    for (_, prev), (_, cur) in zip(equity, equity[1:]):
        if prev > 0:
            out.append(cur / prev - 1)
    return out


def summarize(equity: List[Tuple[str, float]], trades: Sequence[Any],
              fees_total: float, capital: float) -> Dict[str, Any]:
    if not equity:
        return {"error": "no equity curve"}
    start, end = equity[0][1], equity[-1][1]
    n_days = len(equity)
    total_return = (end - start) / start if start else 0.0
    years = max(n_days / TRADING_DAYS_PER_YEAR, 1 / TRADING_DAYS_PER_YEAR)
    annualized = (end / start) ** (1 / years) - 1 if start > 0 and end > 0 else -1.0

    peak, max_dd = equity[0][1], 0.0
    for _, v in equity:
        peak = max(peak, v)
        if peak > 0:
            max_dd = max(max_dd, (peak - v) / peak)

    rets = _returns(equity)
    if len(rets) > 1:
        mu = sum(rets) / len(rets)
        var = sum((r - mu) ** 2 for r in rets) / (len(rets) - 1)
        sd = math.sqrt(var)
        sharpe = mu / sd * math.sqrt(TRADING_DAYS_PER_YEAR) if sd > 0 else 0.0
        downside = math.sqrt(sum(min(0.0, r) ** 2 for r in rets) / len(rets))
        sortino = mu / downside * math.sqrt(TRADING_DAYS_PER_YEAR) if downside > 0 else 0.0
    else:
        sharpe = sortino = 0.0

    pnls = [float(t.pnl) for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    gross_win = sum(wins)
    gross_loss = -sum(losses)
    holding = [t for t in trades]

    return {
        "start_equity": round(start, 2),
        "end_equity": round(end, 2),
        "net_pnl": round(end - start, 2),
        "total_return_pct": round(total_return * 100, 2),
        "annualized_pct": round(annualized * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "sharpe": round(sharpe, 3),
        "sortino": round(sortino, 3),
        "trading_days": n_days,
        "trades": len(trades),
        "win_rate_pct": round(len(wins) / len(pnls) * 100, 2) if pnls else 0.0,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else (999.0 if gross_win else 0.0),
        "avg_trade_pnl": round(sum(pnls) / len(pnls), 2) if pnls else 0.0,
        "best_trade": round(max(pnls), 2) if pnls else 0.0,
        "worst_trade": round(min(pnls), 2) if pnls else 0.0,
        "fees_total": round(fees_total, 2),
        "fees_pct_of_capital": round(fees_total / capital * 100, 3) if capital else 0.0,
        "avg_hold_days": round(
            sum(_hold_days(t) for t in holding) / len(holding), 2
        ) if holding else 0.0,
    }


def _hold_days(trade: Any) -> int:
    """Calendar-day approximation; enough for reporting, not for accounting."""
    from datetime import date
    try:
        a = date(int(trade.opened_d[:4]), int(trade.opened_d[4:6]), int(trade.opened_d[6:8]))
        b = date(int(trade.closed_d[:4]), int(trade.closed_d[4:6]), int(trade.closed_d[6:8]))
        return (b - a).days
    except (ValueError, AttributeError):
        return 0
