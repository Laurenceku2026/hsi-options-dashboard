"""Event-replay backtest engine for HKEX Hang Seng Index options.

Design contracts (deliberately strict, and covered by unit tests):

* Only ``option_chain_daily`` rows up to the current day are visible.  A signal
  computed on day T is queued and filled on day T+1, so no trade can be filled
  with information from the same close that produced it.
* Prices are in index points; cash is in HK$; multiplier = HK$50 per point.
* Exchange + SFC levy = HK$10.54 per side per contract (not user-editable);
  commission is user-editable.
* European exercise: no early exercise, cash settlement on the expiry trading
  day at intrinsic value derived from a put-call-parity spot estimate.
* Daily resolution: no intraday sessions, no intraday stop orders.
"""
from __future__ import annotations

import itertools
import math
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from . import hkex_daily, sim_rules
from .sim_metrics import summarize

CONTRACT_MULTIPLIER = 50
EXCHANGE_FEE_PER_SIDE = 10.54
MIN_TICK_POINTS = 1

MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}

Key = Tuple[str, int, str]  # (expiry, strike, cp)


class EngineError(ValueError):
    pass


@dataclass
class Leg:
    expiry: str
    strike: int
    cp: str
    qty: int  # +1 long, -1 short
    entry_price: float


@dataclass
class Position:
    pid: int
    opened_d: str
    opened_idx: int
    legs: List[Leg]
    lots: int
    entry_points: float
    fees_open: float
    structure: str
    direction: str

    def value_points(self, mid: Callable[[Key], Optional[float]]) -> Optional[float]:
        total = 0.0
        for leg in self.legs:
            px = mid((leg.expiry, leg.strike, leg.cp))
            if px is None:
                return None
            total += leg.qty * px
        return total


@dataclass
class Trade:
    opened_d: str
    closed_d: str
    structure: str
    direction: str
    legs: str
    lots: int
    entry_points: float
    exit_points: float
    pnl: float
    fees: float
    reason: str


@dataclass
class BacktestResult:
    rules: Dict[str, Any]
    start_d: str
    end_d: str
    equity_curve: List[Tuple[str, float]] = field(default_factory=list)
    trades: List[Trade] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    fills: Dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "start_d": self.start_d, "end_d": self.end_d,
            "equity_curve": self.equity_curve,
            "trades": [t.__dict__ for t in self.trades],
            "metrics": self.metrics, "warnings": self.warnings, "fills": self.fills,
        }


# --------------------------------------------------------------------------- #
# Calendar / chain helpers
# --------------------------------------------------------------------------- #

def expiry_ym(expiry: str) -> Tuple[int, int]:
    try:
        mon, yy = expiry.split("-")
        return 2000 + int(yy), MONTHS[mon]
    except (ValueError, KeyError) as exc:
        raise EngineError(f"bad expiry code {expiry}") from exc


def trading_days(conn, start: str = "19000101", end: str = "29991231") -> List[str]:
    return [
        r["d"] for r in conn.execute(
            "SELECT DISTINCT d FROM option_chain_daily WHERE d BETWEEN ? AND ? ORDER BY d",
            (start, end),
        )
    ]


def expiry_trading_day(expiry: str, all_days: List[str]) -> Optional[str]:
    """HKEX HSI options expire on the second-to-last trading day of the month."""
    year, month = expiry_ym(expiry)
    in_month = [d for d in all_days if d[:6] == f"{year}{month:02d}"]
    return in_month[-2] if len(in_month) >= 2 else None


def strike_step(strike: int) -> int:
    """HKEX strike intervals for short-dated HSI options."""
    if strike >= 20_000:
        return 200
    if strike >= 5_000:
        return 100
    return 50


def implied_spot(chain: Dict[Key, Dict[str, Any]], expiry: str) -> Optional[float]:
    """Estimate the forward/spot from put-call parity: F ~= K + C - P.

    The daily report has no index level.  Parity on the near expiry is stable to
    within a few points across strikes, which is enough to locate ATM.
    """
    cand: List[Tuple[float, float]] = []
    for (exp, strike, cp), row in chain.items():
        if exp != expiry or cp != "C" or row["oqp_close"] <= 0:
            continue
        put = chain.get((expiry, strike, "P"))
        if put is None or put["oqp_close"] <= 0:
            continue
        diff = abs(row["oqp_close"] - put["oqp_close"])
        cand.append((diff, strike + row["oqp_close"] - put["oqp_close"]))
    if len(cand) < 3:
        return None
    cand.sort()
    best = cand[:6]
    return sum(v for _, v in best) / len(best)


def ordered_expiries(chain: Dict[Key, Dict[str, Any]], day: str) -> List[str]:
    exps = {k[0] for k in chain}
    return sorted(exps, key=expiry_ym)


def strikes_for(chain: Dict[Key, Dict[str, Any]], expiry: str) -> List[int]:
    return sorted({k[1] for k in chain if k[0] == expiry})


def nearest_strike_index(strikes: List[int], spot: float, offset: int) -> Optional[int]:
    if not strikes or not math.isfinite(spot):
        return None
    base = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
    idx = base + offset
    return idx if 0 <= idx < len(strikes) else None


def load_futu_quotes(conn, start: str, end: str) -> Dict[str, Dict[Key, Tuple[float, float]]]:
    """Real bid/ask from Futu close snapshots, keyed by day then series."""
    out: Dict[str, Dict[Key, Tuple[float, float]]] = defaultdict(dict)
    try:
        rows = conn.execute(
            "SELECT d, expiry, strike, cp, bid, ask FROM futu_chain_snapshot "
            "WHERE d BETWEEN ? AND ?", (start, end),
        )
    except Exception:  # table not created yet
        return {}
    for r in rows:
        if r["bid"] and r["ask"] and r["ask"] >= r["bid"] > 0:
            out[r["d"]][(r["expiry"], int(r["strike"]), r["cp"])] = (
                float(r["bid"]), float(r["ask"]),
            )
    return out


# --------------------------------------------------------------------------- #
# Pricing
# --------------------------------------------------------------------------- #

def mid_price(chain: Dict[Key, Dict[str, Any]], key: Key, rules: Dict[str, Any],
              quotes: Dict[Key, Tuple[float, float]]) -> Optional[float]:
    row = chain.get(key)
    if row is None:
        return None
    oqp = float(row["oqp_close"])
    if oqp <= 0:
        return None
    fill = rules["cost"]["fill"]
    if fill == "auto" and key in quotes:
        bid, ask = quotes[key]
        return (bid + ask) / 2
    if fill == "mid" and row["day_high"] > 0 and row["day_low"] > 0:
        return max(1.0, (row["day_high"] + row["day_low"]) / 2)
    return oqp


def fill_price(chain: Dict[Key, Dict[str, Any]], key: Key, qty: int,
               rules: Dict[str, Any], quotes: Dict[Key, Tuple[float, float]]) -> Optional[float]:
    """Conservative execution: buy at ask, sell at bid, plus slippage ticks."""
    cost = rules["cost"]
    m = mid_price(chain, key, rules, quotes)
    if m is None:
        return None
    if cost["fill"] == "auto" and key in quotes:
        bid, ask = quotes[key]
    else:
        half = cost["spread_points"] / 2
        bid, ask = max(1.0, m - half), m + half
    slip = cost["slippage_ticks"] * MIN_TICK_POINTS
    px = ask + slip if qty > 0 else bid - slip
    return max(1.0, px)


def fees(lots: int, n_legs: int, rules: Dict[str, Any]) -> float:
    return (rules["cost"]["commission_per_side"] + EXCHANGE_FEE_PER_SIDE) * lots * n_legs


# --------------------------------------------------------------------------- #
# Signal / order construction
# --------------------------------------------------------------------------- #

def _walls(chain: Dict[Key, Dict[str, Any]], expiry: str, strikes: List[int],
           spot: float, window: int) -> Tuple[Optional[int], Optional[int]]:
    near = [s for s in strikes if abs(s - spot) <= max(window, 1) * 400]
    if not near:
        near = strikes
    call_oi = [(chain[(expiry, s, "C")]["oi"], s) for s in near if (expiry, s, "C") in chain]
    put_oi = [(chain[(expiry, s, "P")]["oi"], s) for s in near if (expiry, s, "P") in chain]
    resistance = max(call_oi)[1] if call_oi else None
    support = max(put_oi)[1] if put_oi else None
    return resistance, support


def _signal_results(chain: Dict[Key, Dict[str, Any]], rules: Dict[str, Any],
                    expiry: str, strikes: List[int], spot: float, cp: str,
                    vol_hist: Dict[Key, Deque[int]]) -> Tuple[Dict[str, bool], Optional[str]]:
    e = rules["entry"]
    s = rules["selection"]
    center = nearest_strike_index(strikes, spot, 0)
    window = s["strikes_around_atm"]
    lo = max(0, (center or 0) - window)
    hi = min(len(strikes), (center or 0) + window + 1)
    sel = strikes[lo:hi]

    oi_change = sum(
        chain[(expiry, k, cp)]["oi_change"]
        for k in sel if (expiry, k, cp) in chain
    )
    volume = sum(
        chain[(expiry, k, cp)]["volume"]
        for k in sel if (expiry, k, cp) in chain
    )
    hist_vals: List[float] = []
    for k in sel:
        key = (expiry, k, cp)
        hist_vals.extend(vol_hist.get(key, ()))
    avg = sum(hist_vals) / len(hist_vals) if hist_vals else 0

    resistance, support = _walls(chain, expiry, strikes, spot, window)
    wall_dir: Optional[str] = None
    if resistance is not None and spot > resistance + e["wall_break_points"]:
        wall_dir = "call"
    elif support is not None and spot < support - e["wall_break_points"]:
        wall_dir = "put"

    fired = {
        "always": True,
        "oi_change": abs(oi_change) >= e["oi_change_min"],
        "volume_surge": avg > 0 and volume >= e["volume_surge_multiple"] * avg,
        "wall_break": wall_dir is not None,
    }
    return fired, wall_dir


def _direction(rules: Dict[str, Any], spot_hist: List[float], wall_dir: Optional[str]) -> str:
    e = rules["entry"]
    if e["direction"] != "auto":
        return e["direction"]
    if wall_dir:
        return wall_dir
    lb = e["momentum_lookback"]
    if len(spot_hist) >= lb + 1:
        return "call" if spot_hist[-1] >= spot_hist[-1 - lb] else "put"
    return "call"


def _leg_specs(structure: str, direction: str, expiry: str, strikes: List[int],
              spot: float, rules: Dict[str, Any]) -> Optional[List[Tuple[int, str, int]]]:
    """Return (strike, cp, qty) specs, or None when direction/structure disagree."""
    o = rules["order"]
    idx = nearest_strike_index(strikes, spot, o["strike_offset"])
    if idx is None:
        return None
    k = strikes[idx]
    width = o["spread_width_strikes"]
    bullish = direction == "call"
    table = {
        "long_call": (bullish, [(k, "C", 1)]),
        "long_put": (not bullish, [(k, "P", 1)]),
        "short_call": (not bullish, [(k, "C", -1)]),
        "short_put": (bullish, [(k, "P", -1)]),
        "bull_call_spread": (bullish, [(k, "C", 1), (k + width * strike_step(k), "C", -1)]),
        "bear_put_spread": (not bullish, [(k, "P", 1), (k - width * strike_step(k), "P", -1)]),
        # 1C1P = 長 1 call + 長 1 put；1C2P = 長 1 call + 長 2 put（偏淡跨式）。
        # 行使價用 strike_offset 控制 200-400 點價外（每檔 200 點）。
        "1c1p": (True, [(k, "C", 1), (k, "P", 1)]),
        "1c2p": (True, [(k, "C", 1), (k, "P", 2)]),
    }
    ok, specs = table[structure]
    return specs if ok else None


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

def run_backtest(rules: Optional[Dict[str, Any]], start: str, end: str,
                 conn=None, max_days: int = 0) -> BacktestResult:
    rules = sim_rules.normalize_rules(rules)
    own = conn is None
    c = conn or hkex_daily.connect()
    try:
        days = trading_days(c, start, end)
        if len(days) < 3:
            raise EngineError("backtest window needs at least 3 trading days")
        if max_days:
            days = days[:max_days]
        all_days = trading_days(c)
        day_index = {d: i for i, d in enumerate(all_days)}
        expiry_day: Dict[str, Optional[str]] = {}
        quotes = load_futu_quotes(c, days[0], days[-1])

        result = BacktestResult(rules=rules, start_d=days[0], end_d=days[-1])
        cash = float(rules["capital"])
        positions: List[Position] = []
        pending: List[Dict[str, Any]] = []
        trades: List[Trade] = []
        spot_hist: List[float] = []
        vol_hist: Dict[Key, Deque[int]] = defaultdict(lambda: deque(maxlen=10))
        fees_total = 0.0
        halted = False
        pid = 0
        last_entry_d = ""
        fills = {"oqp": 0, "mid": 0, "snapshot": 0, "skipped": 0}
        equity_prev = cash

        stream = hkex_daily.iter_chain(c, days[0], days[-1])
        grouped = itertools.groupby(stream, key=lambda r: r["d"])

        for day, rows in grouped:
            chain: Dict[Key, Dict[str, Any]] = {
                (r["expiry"], int(r["strike"]), r["cp"]): dict(r) for r in rows
            }
            q = quotes.get(day, {})
            exps = ordered_expiries(chain, day)
            for exp in exps:
                if exp not in expiry_day:
                    expiry_day[exp] = expiry_trading_day(exp, all_days)
            near_exp = exps[0] if exps else ""
            spot = implied_spot(chain, near_exp) if near_exp else None
            if spot is not None:
                spot_hist.append(spot)

            def mid(key: Key) -> Optional[float]:
                return mid_price(chain, key, rules, q)

            # -- 1. Fill orders produced on the previous day -----------------
            if not halted:
                for order in pending:
                    specs: List[Tuple[int, str, int]] = order["specs"]
                    legs: List[Leg] = []
                    net = 0.0
                    ok = True
                    for strike, cp, qty in specs:
                        key = (order["expiry"], strike, cp)
                        px = fill_price(chain, key, qty, rules, q)
                        if px is None:
                            ok = False
                            break
                        legs.append(Leg(order["expiry"], strike, cp, qty, px))
                        net += qty * px
                    if not ok:
                        fills["skipped"] += 1
                        continue
                    f = fees(order["lots"], len(legs), rules)
                    cost_hkd = net * CONTRACT_MULTIPLIER * order["lots"] + f
                    if cost_hkd > 0 and cost_hkd > rules["capital"] * rules["risk"]["max_premium_pct"] / 100:
                        fills["skipped"] += 1
                        continue
                    short_exposure = sum(
                        -leg.qty * leg.entry_price * CONTRACT_MULTIPLIER * order["lots"]
                        for leg in legs if leg.qty < 0
                    )
                    if short_exposure > rules["capital"] * rules["risk"]["max_margin_pct"] / 100:
                        fills["skipped"] += 1
                        continue
                    cash -= cost_hkd
                    fees_total += f
                    pid += 1
                    positions.append(Position(
                        pid=pid, opened_d=day, opened_idx=day_index.get(day, 0),
                        legs=legs, lots=order["lots"], entry_points=net,
                        fees_open=f, structure=rules["order"]["structure"],
                        direction=order["direction"],
                    ))
                    last_entry_d = day
                    if rules["cost"]["fill"] == "auto" and any(
                        (order["expiry"], s, cp) in q for s, cp, _ in specs
                    ):
                        fills["snapshot"] += 1
                    else:
                        fills["mid" if rules["cost"]["fill"] == "mid" else "oqp"] += 1
            pending = []

            # -- 2. Exits / settlement ------------------------------------
            still: List[Position] = []
            for pos in positions:
                value = pos.value_points(mid)
                if value is None:
                    fills["skipped"] += 1
                    still.append(pos)
                    continue
                pnl_pct = (value - pos.entry_points) / max(abs(pos.entry_points), 1.0) * 100
                exp = pos.legs[0].expiry
                ed = expiry_day.get(exp)
                dte = (day_index.get(ed, -1) - day_index.get(day, 0)) if ed else 10**6
                hold = day_index.get(day, 0) - pos.opened_idx
                reason = ""
                if pnl_pct >= rules["exit"]["take_profit_pct"]:
                    reason = "take_profit"
                elif pnl_pct <= -rules["exit"]["stop_loss_pct"]:
                    reason = "stop_loss"
                elif hold >= rules["exit"]["max_hold_days"]:
                    reason = "max_hold"
                elif dte <= rules["selection"]["exit_before_expiry_days"]:
                    reason = "before_expiry"
                elif day == days[-1]:
                    reason = "window_end"
                elif ed is not None and day == ed:
                    reason = "expiry_settle"

                if reason == "expiry_settle":
                    settle_points = 0.0
                    for leg in pos.legs:
                        if spot is None:
                            settle_points = pos.entry_points
                            break
                        intrinsic = (max(0.0, spot - leg.strike) if leg.cp == "C"
                                     else max(0.0, leg.strike - spot))
                        settle_points += leg.qty * intrinsic
                    cash += settle_points * CONTRACT_MULTIPLIER * pos.lots
                    pnl = (settle_points - pos.entry_points) * CONTRACT_MULTIPLIER * pos.lots - pos.fees_open
                    trades.append(_mk_trade(pos, day, settle_points, pnl, "expiry_settle"))
                    continue
                if reason:
                    proceed = value * CONTRACT_MULTIPLIER * pos.lots
                    f = fees(pos.lots, len(pos.legs), rules)
                    cash += proceed - f
                    fees_total += f
                    pnl = (value - pos.entry_points) * CONTRACT_MULTIPLIER * pos.lots - pos.fees_open - f
                    trades.append(_mk_trade(pos, day, value, pnl, reason))
                    continue
                still.append(pos)
            positions = still

            equity = cash + sum(
                (pos.value_points(mid) or pos.entry_points) * CONTRACT_MULTIPLIER * pos.lots
                for pos in positions
            )
            result.equity_curve.append((day, round(equity, 2)))
            if not halted and rules["risk"]["daily_loss_limit"] > 0 and equity_prev - equity > rules["risk"]["daily_loss_limit"]:
                halted = True
                result.warnings.append(f"daily loss limit hit on {day}; trading halted")
            equity_prev = equity

            # -- 3. Compute signals for tomorrow (day d data only) -----------
            for key, row in chain.items():
                vol_hist[key].append(int(row["volume"]))
            if halted or spot is None or not near_exp:
                continue
            e, s, o = rules["entry"], rules["selection"], rules["order"]
            if e["cooldown_days"] and last_entry_d:
                if day_index.get(day, 0) - day_index.get(last_entry_d, 0) < e["cooldown_days"]:
                    continue
            if len(positions) >= rules["risk"]["max_positions"]:
                continue
            exp_choices = {"near": 0, "next": 1, "quarter": 2}
            for choice in s["expiries"]:
                ei = exp_choices[choice]
                if ei >= len(exps):
                    continue
                exp = exps[ei]
                ed = expiry_day.get(exp)
                dte = (day_index.get(ed, -1) - day_index.get(day, 0)) if ed else 10**6
                if dte <= 0 or dte > s["max_days_to_expiry"]:
                    continue
                if dte <= 5 and not rules["session"]["entry_on_expiry_week"]:
                    continue
                strikes = strikes_for(chain, exp)
                bullish_guess = _direction(rules, spot_hist, None)
                cp = "C" if bullish_guess == "call" else "P"
                fired, wall_dir = _signal_results(chain, rules, exp, strikes, spot, cp, vol_hist)
                wanted = e["signals"]
                passed = all(fired[x] for x in wanted) if e["signal_mode"] == "all" else any(fired[x] for x in wanted)
                if not passed:
                    continue
                direction = _direction(rules, spot_hist, wall_dir)
                specs = _leg_specs(o["structure"], direction, exp, strikes, spot, rules)
                if specs is None:
                    continue
                primary = (exp, specs[0][0], specs[0][1])
                row = chain.get(primary)
                if row is None or row["oqp_close"] < s["min_premium"] or row["oi"] < s["min_oi"] or row["volume"] < s["min_volume"]:
                    continue
                if any((exp, k, c) not in chain for k, c, _ in specs):
                    continue
                pending.append({"expiry": exp, "specs": specs, "lots": o["lots"], "direction": direction})
                if len(pending) >= e["max_entries_per_day"]:
                    break

        result.trades = trades
        result.fills = fills
        result.metrics = summarize(result.equity_curve, trades, fees_total, rules["capital"])
        if not any(fills[k] for k in ("oqp", "mid", "snapshot")):
            result.warnings.append("no orders were filled; try relaxing signals or selection filters")
        if rules["cost"]["fill"] == "auto" and not quotes:
            result.warnings.append("no Futu bid/ask snapshots in this window; used assumed spread")
        result.warnings.append("margin is a simplified exposure cap, not HKEX PRiME")
        result.warnings.append("spot is estimated from put-call parity; no intraday stops")
        return result
    finally:
        if own:
            c.close()


def _mk_trade(pos: Position, closed_d: str, exit_points: float, pnl: float, reason: str) -> Trade:
    desc = " ".join(
        f"{'L' if l.qty > 0 else 'S'} {l.expiry} {l.strike}{l.cp}" for l in pos.legs
    )
    return Trade(
        opened_d=pos.opened_d, closed_d=closed_d, structure=pos.structure,
        direction=pos.direction, legs=desc, lots=pos.lots,
        entry_points=round(pos.entry_points, 2), exit_points=round(exit_points, 2),
        pnl=round(pnl, 2), fees=round(pos.fees_open, 2), reason=reason,
    )
