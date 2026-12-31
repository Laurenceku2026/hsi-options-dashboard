"""Daily A/B/X snapshots and 5-minute intraday chain snapshots.

Two things the HKEX daily market report cannot give us:

* the aggressive buy / sell split (A/B/X) of today's trades, and
* any intraday price path (only OHLC of the day session is published).

Both can only be accumulated from now on, so this module stores Futu OpenD
observations into the market database:

``abx_daily_snapshot``   - one row per contract per day, tick-derived A/B/X
``futu_intraday_snapshot`` - one row per contract per 5-minute bar, with real
                            bid/ask, last, IV, volume, OI and Greeks

Intraday rows are kept for a rolling 6 months; daily A/B/X rows and the HKEX
daily chain are capped at 3 years by ``data_retention``.  Capture never raises on
OpenD failure: the log
table records ``unavailable`` / ``empty`` so a timer run is always harmless.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import hkex_daily
from .chain_gate import get_option_chain
from .tick_flow import _abx_shares

SCHEMA = """
CREATE TABLE IF NOT EXISTS abx_daily_snapshot (
    d TEXT NOT NULL,
    expiry TEXT NOT NULL,
    strike INTEGER NOT NULL,
    cp TEXT NOT NULL,
    code TEXT NOT NULL,
    a_pct REAL, b_pct REAL, x_pct REAL,
    a_turnover REAL, b_turnover REAL, x_turnover REAL,
    tick_sample INTEGER,
    c_com TEXT,
    captured_at TEXT NOT NULL,
    PRIMARY KEY (d, expiry, strike, cp)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_abx_daily_expiry
    ON abx_daily_snapshot (expiry, cp, strike, d);
CREATE TABLE IF NOT EXISTS abx_daily_log (
    d TEXT PRIMARY KEY,
    rows INTEGER NOT NULL,
    ticks INTEGER NOT NULL,
    status TEXT NOT NULL,
    note TEXT DEFAULT '',
    captured_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS futu_intraday_snapshot (
    ts TEXT NOT NULL,
    d TEXT NOT NULL,
    expiry TEXT NOT NULL,
    strike INTEGER NOT NULL,
    cp TEXT NOT NULL,
    code TEXT NOT NULL,
    bid REAL, ask REAL, last REAL, iv REAL,
    volume INTEGER, oi INTEGER,
    delta REAL, gamma REAL, vega REAL, theta REAL,
    spot REAL,
    captured_at TEXT NOT NULL,
    PRIMARY KEY (ts, expiry, strike, cp)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_intraday_series
    ON futu_intraday_snapshot (expiry, cp, strike, ts);
CREATE INDEX IF NOT EXISTS ix_intraday_ts
    ON futu_intraday_snapshot (ts);
CREATE TABLE IF NOT EXISTS futu_intraday_log (
    ts TEXT PRIMARY KEY,
    rows INTEGER NOT NULL,
    spot REAL,
    status TEXT NOT NULL,
    note TEXT DEFAULT '',
    captured_at TEXT NOT NULL
);
-- After-hours (T+1) HSI FUTURES main-continuous price path.
-- The spot index HK.800000 and HSI options do NOT trade at night, so the
-- night session is captured as ONE lightweight futures price per 5-min bar
-- and never mixed into the option-chain intraday table.
CREATE TABLE IF NOT EXISTS futu_night_snapshot (
    ts TEXT PRIMARY KEY,
    d TEXT NOT NULL,
    last REAL,
    spot_ref REAL,
    captured_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_night_day ON futu_night_snapshot (d);
"""

# HKEX HSI options day session 09:30-16:30. The after-hours (T+1) session is
# deliberately excluded to keep the rolling intraday table small.
# A small margin on each side avoids missing the first/last bar of a timer run.
_SESSION_WINDOWS: Tuple[Tuple[int, int], ...] = ((9 * 60 + 25, 16 * 60 + 35),)
# Friend's "day range" starts with the night HSI (GHSI) at 22:30 HKT; a few
# minutes of margin on each side, ending with the HKEX T+1 close at 03:00.
NIGHT_FUTURES_CODE = "HK.HSImain"
_NIGHT_START = 22 * 60 + 25   # 22:25 (pre-open margin for 22:30)
_NIGHT_END = 3 * 60 + 5       # 03:05 (post-close margin)
RETENTION_MONTHS = 6
MONTH_ABBR = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
              "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def connect():
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def hkt_now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Hong_Kong"))


def hkt_today() -> str:
    return hkt_now().strftime("%Y%m%d")


def bar_ts(now: Optional[datetime] = None) -> str:
    """Floor a HKT datetime to a 5-minute bucket: YYYYMMDDHHMM."""
    dt = now or hkt_now()
    return dt.strftime("%Y%m%d") + f"{dt.hour:02d}{(dt.minute // 5) * 5:02d}"


def in_trading_session(now: Optional[datetime] = None) -> bool:
    dt = now or hkt_now()
    if dt.weekday() >= 5:  # Sat / Sun
        return False
    minute = dt.hour * 60 + dt.minute
    return any(lo <= minute <= hi for lo, hi in _SESSION_WINDOWS)


def _next_weekday(day) -> str:
    """Roll a date forward to the next Mon-Fri trading day (YYYYMMDD)."""
    from datetime import date, timedelta as _td
    cur = day if isinstance(day, date) else datetime.strptime(str(day), "%Y%m%d").date()
    while cur.weekday() >= 5:
        cur += _td(days=1)
    return cur.strftime("%Y%m%d")


def in_night_session(now: Optional[datetime] = None) -> bool:
    """HKEX T+1 futures session: ~22:30 HKT -> 03:00 next morning."""
    dt = now or hkt_now()
    minute = dt.hour * 60 + dt.minute
    if _NIGHT_START <= minute <= 23 * 60 + 59:
        return dt.weekday() <= 4          # Mon-Fri evening
    if minute <= _NIGHT_END:
        return 1 <= dt.weekday() <= 5     # Tue-Sat small hours belong to previous evening
    return False


def night_session_day(now: Optional[datetime] = None) -> str:
    """Trading day a night bar BELONGS TO (evening bars -> next trading day)."""
    dt = now or hkt_now()
    day = dt.date()
    if dt.hour >= 22:
        day = day + timedelta(days=1)
    return _next_weekday(day)


def expiry_code(strike_time: str) -> str:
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


def open_context(host: str = "127.0.0.1", port: int = 11111):
    from futu import OpenQuoteContext
    return OpenQuoteContext(host=host, port=port)


def option_catalog(ctx, max_expiries: int = 13,
                   max_contracts: int = 600) -> Dict[str, Tuple[str, int, str]]:
    """``code -> (expiry, strike, C/P)`` for monthly series only.

    Weekly expiries are skipped: HKEX daily reports do not list them, so they
    cannot be aligned with the historical chain used by the replay engine.
    """
    from futu import RET_OK

    out: Dict[str, Tuple[str, int, str]] = {}
    ret, exp = ctx.get_option_expiration_date("HK.800000")
    if ret != RET_OK:
        raise RuntimeError(f"expiration_date: {exp}")
    monthly = exp[exp["expiration_cycle"] == "MONTH"].head(max_expiries)
    for r in monthly.itertuples():
        strike_time = str(r.strike_time)[:10]
        code = expiry_code(strike_time)
        ret, chain = get_option_chain(ctx, "HK.800000", start=strike_time, end=strike_time)
        if ret != RET_OK or chain is None or chain.empty:
            continue
        for c in chain.itertuples():
            try:
                strike = float(c.strike_price)
            except (TypeError, ValueError):
                continue
            if strike != int(strike):
                continue
            out[str(c.code)] = (code, int(strike), "C" if c.option_type == "CALL" else "P")
            if len(out) >= max_contracts:
                return out
    return out


def underlying_spot(ctx) -> float:
    from futu import RET_OK
    try:
        ret, snap = ctx.get_market_snapshot(["HK.800000"])
        if ret == RET_OK and snap is not None and not snap.empty:
            return _f(snap.iloc[0].get("last_price"))
    except Exception:
        pass
    return 0.0


def _quote_rows(ctx, codes: List[str], pause: float = 0.15, chunk: int = 200):
    from futu import RET_OK
    for i in range(0, len(codes), chunk):
        ret, part = ctx.get_market_snapshot(codes[i:i + chunk])
        if ret == RET_OK and part is not None:
            yield part
        if pause and i + chunk < len(codes):
            time.sleep(pause)


def ticker_pace(times: List[float], window: float = 30.0, max_calls: int = 9) -> float:
    """Slide-window pacing for ``get_rt_ticker`` (~10 calls / 30s on OpenD).

    The limit is account-wide; this in-process window keeps the 16:50 capture
    from exhausting it in one burst (the app's refresh is the other consumer).
    """
    now = time.time()
    times[:] = [t for t in times if t > now - window]
    if len(times) >= max_calls:
        time.sleep(max(0.05, float(times[0]) + window - now + 0.2))
        now = time.time()
        times[:] = [t for t in times if t > now - window]
    times.append(time.time())
    return times[-1]


def _com(cp: str, a: float, b: float, x: float) -> str:
    if cp == "C":
        buckets = (("LC", a), ("SC", b), ("NEUTRAL", x))
    else:
        buckets = (("LP", a), ("SP", b), ("NEUTRAL", x))
    label, share = max(buckets, key=lambda kv: kv[1])
    if label == "NEUTRAL" or share <= 0:
        return "NEUTRAL"
    return f"{label}{int(round(share * 100)):d}"


def capture_abx_day(day: Optional[str] = None, *, host: str = "127.0.0.1",
                     port: int = 11111, max_expiries: int = 13,
                     max_contracts: int = 600, num: int = 1000,
                     conn=None) -> Dict[str, Any]:
    """Aggregate each contract's recent ticks into a per-day A/B/X row."""
    from futu import RET_OK, SubType

    day = day or hkt_today()
    own = conn is None
    c = conn or connect()
    now = hkt_now().isoformat(timespec="seconds")
    result = {"d": day, "rows": 0, "ticks": 0, "status": "ok", "note": "", "captured_at": now}
    try:
        ctx = open_context(host, port)
        try:
            catalog = option_catalog(ctx, max_expiries, 1200)
            if not catalog:
                result.update(status="empty", note="no monthly option codes returned")
                return result
            # Only contracts that actually traded today can have a tick
            # sample. The catalog starts at the lowest strike of the nearest
            # monthly expiry (mostly deep OTM, zero ticks); a snapshot pass
            # picks the active ones first and keeps the daily job short.
            active: List[Tuple[str, int]] = []
            for part in _quote_rows(ctx, list(catalog), pause=0.15):
                for r in part.itertuples():
                    code = str(r.code)
                    if code in catalog:
                        active.append((code, _i(r.volume)))
            active.sort(key=lambda kv: kv[1], reverse=True)
            codes = [code for code, vol in active if vol > 0][:max_contracts]
            if not codes:
                codes = [code for code, _ in active][:max_contracts]
            # ``get_rt_ticker`` refuses to run unless TICKER was subscribed
            # first and is rate limited to ~10 calls / 30s.  The old code
            # ignored subscribe()'s return value and fired every call back to
            # back, which is why the 16:50 job kept reporting "no usable tick
            # samples" even though LV2 ticker permission is available.
            sub_notes: List[str] = []
            for i in range(0, len(codes), 100):
                try:
                    sret, smsg = ctx.subscribe(codes[i:i + 100], [SubType.TICKER],
                                               subscribe_push=False)
                    if sret != RET_OK:
                        sub_notes.append(f"sub@{i}: {smsg}")
                except Exception as exc:
                    sub_notes.append(f"sub@{i}: {type(exc).__name__}")
            stored = ticks = tried = 0
            pace: List[float] = []
            for code in codes:
                ticker_pace(pace)
                tried += 1
                try:
                    ret, tk = ctx.get_rt_ticker(code, num=num)
                except Exception:
                    continue
                if ret != RET_OK or tk is None or tk.empty:
                    continue
                turn = _abx_shares(tk, "turnover")
                vol = _abx_shares(tk, "volume")
                share = turn or vol
                if share is None:
                    continue
                a, b, x = share["a"], share["b"], share["x"]
                expiry, strike, cp = catalog[code]
                t_turn = turn["total"] if turn else 0.0
                c.execute(
                    "INSERT OR REPLACE INTO abx_daily_snapshot "
                    "(d,expiry,strike,cp,code,a_pct,b_pct,x_pct,a_turnover,b_turnover,"
                    " x_turnover,tick_sample,c_com,captured_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (day, expiry, strike, cp, code, a, b, x,
                     a * t_turn, b * t_turn, x * t_turn, int(len(tk)),
                     _com(cp, a, b, x), now),
                )
                stored += 1
                ticks += int(len(tk))
                # get_rt_ticker is rate limited (~10 calls / 30s), so a full
                # pass takes minutes. Commit in small batches: otherwise this
                # connection holds the SQLite write lock and blocks the
                # 5-minute intraday snapshot for the whole pass.
                if stored % 20 == 0:
                    c.commit()
            result["rows"], result["ticks"] = stored, ticks
            if sub_notes:
                result["note"] = "; ".join(sub_notes[:2])
            if stored == 0:
                result.update(status="empty", note=(
                    f"no usable tick samples (tried={tried}, sub_errors={len(sub_notes)}"
                    + (": " + "; ".join(sub_notes[:2]) if sub_notes else "") + ")"))
            c.commit()
            return result
        finally:
            ctx.close()
    except Exception as exc:  # noqa: BLE001 - OpenD may be down / futu missing
        result.update(status="unavailable", note=f"{type(exc).__name__}: {str(exc)[:180]}")
        return result
    finally:
        c.execute(
            "INSERT OR REPLACE INTO abx_daily_log (d,rows,ticks,status,note,captured_at) "
            "VALUES (?,?,?,?,?,?)",
            (day, result["rows"], result["ticks"], result["status"], result["note"], now),
        )
        c.commit()
        if own:
            c.close()


def capture_intraday(now: Optional[datetime] = None, *, host: str = "127.0.0.1",
                    port: int = 11111, max_expiries: int = 13,
                    max_contracts: int = 600, pause: float = 0.15,
                    force: bool = False, conn=None) -> Dict[str, Any]:
    """Store one 5-minute bar of the whole monthly option chain."""
    dt = now or hkt_now()
    ts = bar_ts(dt)
    own = conn is None
    c = conn or connect()
    captured = dt.isoformat(timespec="seconds")
    result = {"ts": ts, "rows": 0, "spot": 0.0, "status": "ok", "note": "", "captured_at": captured}
    if not force and not in_trading_session(dt):
        result.update(status="off_session")
        return result
    try:
        ctx = open_context(host, port)
        try:
            catalog = option_catalog(ctx, max_expiries, max(max_contracts, 1200))
            spot = underlying_spot(ctx)
            result["spot"] = spot
            if not catalog:
                result.update(status="empty", note="no monthly option codes returned")
                return result
            stored = 0
            for part in _quote_rows(ctx, list(catalog), pause):
                for r in part.itertuples():
                    code = str(r.code)
                    expiry, strike, cp = catalog.get(code, ("", 0, ""))
                    if not expiry or _i(r.volume) <= 0:
                        continue  # only contracts that traded today
                    c.execute(
                        "INSERT OR REPLACE INTO futu_intraday_snapshot "
                        "(ts,d,expiry,strike,cp,code,bid,ask,last,iv,volume,oi,"
                        " delta,gamma,vega,theta,spot,captured_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (ts, ts[:8], expiry, strike, cp, code,
                         _f(r.bid_price), _f(r.ask_price), _f(r.last_price),
                         _f(r.option_implied_volatility), _i(r.volume),
                         _i(r.option_open_interest), _f(r.option_delta),
                         _f(r.option_gamma), _f(r.option_vega), _f(r.option_theta),
                         spot, captured),
                    )
                    stored += 1
                    if stored % 200 == 0:
                        c.commit()
            result["rows"] = stored
            if stored == 0:
                result.update(status="empty", note="OpenD returned no usable quotes")
            cutoff = (dt - timedelta(days=RETENTION_MONTHS * 31)).strftime("%Y%m%d") + "0000"
            c.execute("DELETE FROM futu_intraday_snapshot WHERE ts < ?", (cutoff,))
            c.execute("DELETE FROM futu_intraday_log WHERE ts < ?", (cutoff,))
            c.commit()
            return result
        finally:
            ctx.close()
    except Exception as exc:  # noqa: BLE001
        result.update(status="unavailable", note=f"{type(exc).__name__}: {str(exc)[:180]}")
        return result
    finally:
        if result["status"] != "off_session":
            c.execute(
                "INSERT OR REPLACE INTO futu_intraday_log (ts,rows,spot,status,note,captured_at) "
                "VALUES (?,?,?,?,?,?)",
                (ts, result["rows"], result["spot"], result["status"], result["note"], captured),
            )
            c.commit()
        if own:
            c.close()


def capture_night(now: Optional[datetime] = None, *, host: str = "127.0.0.1",
                  port: int = 11111, force: bool = False, conn=None) -> Dict[str, Any]:
    """One 5-min bar of the HSI FUTURES main-continuous price during T+1.

    Deliberately does NOT touch ``futu_intraday_snapshot``: at night the spot
    index and HSI options are closed, so re-using their stale quotes would
    fabricate a flat "night session".  The futures price is kept separate,
    tagged with the trading day it belongs to (evening -> next day).
    """
    dt = now or hkt_now()
    ts = bar_ts(dt)
    d = night_session_day(dt)
    captured = dt.isoformat(timespec="seconds")
    own = conn is None
    c = conn or connect()
    result = {"ts": ts, "d": d, "code": NIGHT_FUTURES_CODE, "last": 0.0,
              "spot_ref": 0.0, "status": "ok", "note": "", "captured_at": captured}
    if not force and not in_night_session(dt):
        result.update(status="off_session")
        if own:
            c.close()
        return result
    try:
        from futu import RET_OK
        ctx = open_context(host, port)
        try:
            ret, snap = ctx.get_market_snapshot([NIGHT_FUTURES_CODE, "HK.800000"])
            if ret != RET_OK or snap is None or snap.empty:
                result.update(status="empty", note="OpenD returned no night quote")
                return result
            prices = {str(r.code): _f(r.last_price) for r in snap.itertuples()}
            last = prices.get(NIGHT_FUTURES_CODE, 0.0)
            if last <= 0:
                result.update(status="empty", note="night futures last price unavailable")
                return result
            result["last"] = last
            result["spot_ref"] = prices.get("HK.800000", 0.0)
            c.execute(
                "INSERT OR REPLACE INTO futu_night_snapshot "
                "(ts,d,last,spot_ref,captured_at) VALUES (?,?,?,?,?)",
                (ts, d, last, result["spot_ref"], captured),
            )
            cutoff = (dt - timedelta(days=RETENTION_MONTHS * 31)).strftime("%Y%m%d") + "0000"
            c.execute("DELETE FROM futu_night_snapshot WHERE ts < ?", (cutoff,))
            c.commit()
            return result
        finally:
            ctx.close()
    except Exception as exc:  # noqa: BLE001
        result.update(status="unavailable", note=f"{type(exc).__name__}: {str(exc)[:180]}")
        return result
    finally:
        if own:
            c.close()


def coverage(conn=None) -> Dict[str, Any]:
    own = conn is None
    c = conn or connect()
    try:
        a = c.execute(
            "SELECT COUNT(DISTINCT d) days, COUNT(*) rows, COALESCE(SUM(tick_sample),0) ticks, "
            "MIN(d) first_day, MAX(d) last_day FROM abx_daily_snapshot"
        ).fetchone()
        b = c.execute(
            "SELECT COUNT(DISTINCT ts) bars, COUNT(*) rows, MIN(ts) first_ts, MAX(ts) last_ts "
            "FROM futu_intraday_snapshot"
        ).fetchone()
        try:
            n = c.execute(
                "SELECT COUNT(*) bars, MIN(ts) first_ts, MAX(ts) last_ts, "
                "COUNT(DISTINCT d) days FROM futu_night_snapshot"
            ).fetchone()
            night = {"night_bars": int(n["bars"] or 0), "night_days": int(n["days"] or 0),
                     "night_first_ts": n["first_ts"], "night_last_ts": n["last_ts"]}
        except Exception:  # noqa: BLE001 - table may not exist on an external conn
            night = {"night_bars": 0, "night_days": 0,
                     "night_first_ts": None, "night_last_ts": None}
        return {
            "abx_days": int(a["days"] or 0), "abx_rows": int(a["rows"] or 0),
            "abx_ticks": int(a["ticks"] or 0), "abx_first": a["first_day"],
            "abx_last": a["last_day"],
            "bars": int(b["bars"] or 0), "intraday_rows": int(b["rows"] or 0),
            "first_ts": b["first_ts"], "last_ts": b["last_ts"],
            **night,
        }
    finally:
        if own:
            c.close()


def latest_bar(conn=None) -> str:
    own = conn is None
    c = conn or connect()
    try:
        row = c.execute(
            "SELECT MAX(ts) ts FROM futu_intraday_log WHERE status='ok' AND rows>0"
        ).fetchone()
        return str(row["ts"] or "")
    finally:
        if own:
            c.close()


def bar_chain(conn, ts: str) -> Dict[Tuple[str, int, str], Dict[str, Any]]:
    """One 5-minute bar as ``(expiry, strike, cp) -> row`` for the paper engine."""
    rows = conn.execute(
        "SELECT * FROM futu_intraday_snapshot WHERE ts=?", (ts,)
    ).fetchall()
    return {(r["expiry"], int(r["strike"]), r["cp"]): dict(r) for r in rows}
