"""Daily Futu OpenD close-of-day option chain snapshot.

The HKEX daily market report has an official quoted price (O.Q.P.) but no
bid/ask.  This module stores Futu's real bid/ask, IV, volume, OI and Greeks for
each monthly series so ``sim_engine`` can use real spreads instead of the
conservative ``spread_points`` assumption (``cost.fill = "auto"``).

Key mapping: Futu ``strike_time`` (YYYY-MM-DD, MONTH cycle) -> HKEX ``MON-YY``
expiry code; ``option_type`` CALL/PUT -> ``C``/``P``; ``strike_price`` -> int.
Weekly expiries are skipped because the HKEX daily report does not list them.
"""
from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import hkex_daily
from .chain_gate import get_option_chain

SCHEMA = """
CREATE TABLE IF NOT EXISTS futu_chain_snapshot (
    d TEXT NOT NULL,
    expiry TEXT NOT NULL,
    strike INTEGER NOT NULL,
    cp TEXT NOT NULL,
    code TEXT NOT NULL,
    bid REAL, ask REAL, last REAL, iv REAL,
    volume INTEGER, oi INTEGER,
    delta REAL, gamma REAL, vega REAL, theta REAL,
    captured_at TEXT NOT NULL,
    PRIMARY KEY (d, expiry, strike, cp)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_futu_snapshot_expiry
    ON futu_chain_snapshot (expiry, cp, strike, d);
CREATE TABLE IF NOT EXISTS futu_snapshot_log (
    d TEXT PRIMARY KEY,
    rows INTEGER NOT NULL,
    status TEXT NOT NULL,
    note TEXT DEFAULT '',
    captured_at TEXT NOT NULL
);
"""

MONTH_ABBR = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
              "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def connect():
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def hkt_today() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d")


def expiry_code(strike_time: str) -> str:
    """'2026-12-30' -> 'DEC-26'."""
    y, m, _ = str(strike_time)[:10].split("-")
    return f"{MONTH_ABBR[int(m) - 1]}-{y[2:]}"


def _f(v: Any) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _i(v: Any) -> int:
    return int(_f(v))


def capture_day(day: Optional[str] = None, *, host: str = "127.0.0.1", port: int = 11111,
                 conn=None, max_expiries: int = 13, pause: float = 0.15) -> Dict[str, Any]:
    """Fetch and store one day's chain. Never raises on OpenD unavailability."""
    day = day or hkt_today()
    own = conn is None
    c = conn or connect()
    now = datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")
    result = {"d": day, "rows": 0, "status": "ok", "note": "", "captured_at": now}
    try:
        from futu import RET_OK, OpenQuoteContext

        ctx = OpenQuoteContext(host=host, port=port)
        try:
            ret, exp = ctx.get_option_expiration_date("HK.800000")
            if ret != RET_OK:
                result.update(status="unavailable", note=f"expiration_date: {exp}")
                return result
            monthly = exp[exp["expiration_cycle"] == "MONTH"].head(max_expiries)
            pairs: List[Tuple[str, str]] = [
                (str(r.strike_time)[:10], expiry_code(r.strike_time)) for r in monthly.itertuples()
            ]
            stored = 0
            for strike_time, exp_code in pairs:
                ret, chain = get_option_chain(ctx, "HK.800000", start=strike_time, end=strike_time)
                if ret != RET_OK or chain is None or chain.empty:
                    continue
                codes = chain["code"].tolist()
                meta = {
                    str(r.code): (float(r.strike_price), "C" if r.option_type == "CALL" else "P")
                    for r in chain.itertuples()
                }
                snapshots = []
                for i in range(0, len(codes), 200):
                    ret, part = ctx.get_market_snapshot(codes[i:i + 200])
                    if ret == RET_OK and part is not None:
                        snapshots.append(part)
                    if pause and i + 200 < len(codes):
                        time.sleep(pause)
                for part in snapshots:
                    for r in part.itertuples():
                        code = str(r.code)
                        if code not in meta:
                            continue
                        strike, cp = meta[code]
                        if strike != int(strike):
                            continue  # HKEX report uses whole index points
                        c.execute(
                            "INSERT OR REPLACE INTO futu_chain_snapshot "
                            "(d,expiry,strike,cp,code,bid,ask,last,iv,volume,oi,"
                            "delta,gamma,vega,theta,captured_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (day, exp_code, int(strike), cp, code,
                             _f(r.bid_price), _f(r.ask_price), _f(r.last_price),
                             _f(r.option_implied_volatility), _i(r.volume),
                             _i(r.option_open_interest), _f(r.option_delta),
                             _f(r.option_gamma), _f(r.option_vega), _f(r.option_theta), now),
                        )
                        stored += 1
            result["rows"] = stored
            if stored == 0:
                result.update(status="empty", note="OpenD returned no usable quotes")
            c.commit()
            return result
        finally:
            ctx.close()
    except Exception as exc:  # noqa: BLE001 - OpenD may be down / futu not installed
        result.update(status="unavailable", note=f"{type(exc).__name__}: {str(exc)[:180]}")
        return result
    finally:
        c.execute(
            "INSERT OR REPLACE INTO futu_snapshot_log (d,rows,status,note,captured_at) "
            "VALUES (?,?,?,?,?)",
            (day, result["rows"], result["status"], result["note"], now),
        )
        c.commit()
        if own:
            c.close()


def snapshot_coverage(conn=None) -> Dict[str, Any]:
    own = conn is None
    c = conn or connect()
    try:
        row = c.execute(
            "SELECT COUNT(DISTINCT d) days, MIN(d) first_day, MAX(d) last_day, COUNT(*) rows, "
            "SUM(CASE WHEN bid>0 AND ask>0 AND ask>=bid THEN 1 ELSE 0 END) quoted "
            "FROM futu_chain_snapshot"
        ).fetchone()
        return {
            "days": row["days"], "first_day": row["first_day"], "last_day": row["last_day"],
            "rows": row["rows"], "quoted": row["quoted"] or 0,
        }
    finally:
        if own:
            c.close()
