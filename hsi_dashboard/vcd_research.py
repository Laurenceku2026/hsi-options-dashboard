"""VCD as a RESEARCH field: a turnover-based daily index RANGE.

CONFIRMED DEFINITION (replaces the earlier inferred pivot)
---------------------------------------------------------
The earlier reading (a turnover-weighted Call/Put pivot used as a 最痛價 /
分水嶺 stand-in) was only half right.  The confirmed meaning is:

    VCD = a program that reads the daily OPTION TURNOVER (期權盤路) and
          outputs the expected RANGE (上下區間) of the Hang Seng Index for
          that day - NOT a single pivot level.

Two important qualifications from the same explanation:

* Its range hits are judged not very accurate, so it is NOT adopted as the
  main method; this module keeps it strictly as a comparison arm.
* The approach judged most accurate is the CORRELATION between 未平倉合約
  (open interest) and the AB 盤 flow, which computes each day's range.
  That arm is deliberately NOT implemented here: its detailed derivation is
  expected in a follow-up (2026-01-01), so hard-coding a guess would be
  throwaway work.

Formula (per trading day / per expiry)
-------------------------------------
For every strike K::

    call_to(K) = SUM(price * volume * CONTRACT_MULTIPLIER) over CALL contracts
    put_to(K)  = SUM(price * volume * CONTRACT_MULTIPLIER) over PUT contracts
    net(K)     = call_to(K) - put_to(K)
    turnover(K) = call_to(K) + put_to(K)
    range_low  = 10th percentile of K weighted by turnover(K)
    range_high = 90th percentile of K weighted by turnover(K)

``range_low`` / ``range_high`` are the VCD output (a range).  ``vcd_level``
(``|net|``-weighted pivot), ``vcd_bias``, side centres and ``vcd_width`` are
extra derived descriptors kept for comparison only; ``max_pain`` is the
classic OI baseline.  None of these produce a trading signal.

STRICT BOUNDARY
---------------
Research only.  This module writes ``research_vcd`` and nothing else.  It is
NOT imported by ``sim_rules``, ``paper_engine``, ``sim_engine`` or
``daily_forecast`` and produces no trading signal.  Public pages, account
isolation and the production forecast path are untouched.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import hkex_daily

CONTRACT_MULTIPLIER = 50.0  # HSI options: HK$50 per index point
DEFINITION = "turnover-range-v2"
DEFINITION_STATUS = "confirmed: turnover-based daily range; not adopted (low accuracy)"
SOURCES = ("hkex_daily", "futu_snapshot")
ALL_EXPIRY = "ALL"
_RANGE_Q = 0.10  # 10th / 90th weighted percentiles -> 80% turnover coverage
_NOTE = "confirmed turnover-range definition; comparison arm only, not adopted"

SCHEMA = """
CREATE TABLE IF NOT EXISTS research_vcd (
    d TEXT NOT NULL,
    expiry TEXT NOT NULL,
    source TEXT NOT NULL,
    definition TEXT NOT NULL,
    ready INTEGER NOT NULL DEFAULT 0,
    range_low REAL,
    range_high REAL,
    vcd_level REAL,
    call_center REAL,
    put_center REAL,
    vcd_bias REAL,
    vcd_width REAL,
    vcd_top3_share REAL,
    max_pain REAL,
    vcd_vs_max_pain REAL,
    total_call_turnover REAL,
    total_put_turnover REAL,
    total_turnover REAL,
    net_turnover REAL,
    contracts INTEGER,
    strikes INTEGER,
    note TEXT DEFAULT '',
    computed_at TEXT NOT NULL,
    PRIMARY KEY (d, expiry, source)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_research_vcd_ready
    ON research_vcd (ready, d);
"""

INSERT_SQL = (
    "INSERT OR REPLACE INTO research_vcd "
    "(d,expiry,source,definition,ready,range_low,range_high,vcd_level,"
    "call_center,put_center,vcd_bias,vcd_width,vcd_top3_share,max_pain,"
    "vcd_vs_max_pain,total_call_turnover,total_put_turnover,total_turnover,"
    "net_turnover,contracts,strikes,note,computed_at) "
    "VALUES (" + ",".join("?" * 23) + ")"
)


def _get(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return getattr(row, key, default)


def _f(value: Any) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return 0.0
    return out if math.isfinite(out) else 0.0


def strike_table(
    rows: Iterable[Any],
    *,
    price_key: str = "price",
    volume_key: str = "volume",
    oi_key: str = "oi",
    cp_key: str = "cp",
    strike_key: str = "strike",
    multiplier: float = CONTRACT_MULTIPLIER,
) -> Tuple[Dict[float, Dict[str, float]], int]:
    """Aggregate contract rows into ``{strike: {call_to, put_to, call_oi, put_oi}}``.

    Rows with ``volume=0`` are kept because ``max_pain`` needs open interest
    even when nothing traded at that strike that day.
    """
    table: Dict[float, Dict[str, float]] = {}
    contracts = 0
    for row in rows or ():
        cp = str(_get(row, cp_key, "") or "").strip().upper()
        if cp.startswith("C"):
            side = "call"
        elif cp.startswith("P"):
            side = "put"
        else:
            continue
        strike = _f(_get(row, strike_key))
        if strike <= 0:
            continue
        price = max(_f(_get(row, price_key)), 0.0)
        volume = max(_f(_get(row, volume_key)), 0.0)
        oi = max(_f(_get(row, oi_key)), 0.0)
        entry = table.setdefault(
            strike, {"call_to": 0.0, "put_to": 0.0, "call_oi": 0.0, "put_oi": 0.0}
        )
        entry[side + "_to"] += price * volume * multiplier
        entry[side + "_oi"] += oi
        contracts += 1
    return table, contracts


def _max_pain(table: Dict[float, Dict[str, float]]) -> Optional[float]:
    """Classic OI-based max pain, as a comparison baseline (index points)."""
    strikes = sorted(table)
    call_oi = [(k, table[k]["call_oi"]) for k in strikes if table[k]["call_oi"] > 0]
    put_oi = [(k, table[k]["put_oi"]) for k in strikes if table[k]["put_oi"] > 0]
    if not call_oi and not put_oi:
        return None
    best: Optional[Tuple[float, float]] = None
    for k in strikes:
        pain = sum(oi * max(k - kc, 0.0) for kc, oi in call_oi)
        pain += sum(oi * max(kp - k, 0.0) for kp, oi in put_oi)
        if best is None or pain < best[0] - 1e-9:
            best = (pain, k)
    return float(best[1]) if best else None


def _weighted_quantile(
    strikes: List[float], weights: Dict[float, float], q: float
) -> Optional[float]:
    """Strike at the ``q`` weighted percentile (strikes must be sorted)."""
    total = sum(weights.values())
    if total <= 0:
        return None
    acc, target = 0.0, q * total
    for k in strikes:
        acc += weights[k]
        if acc >= target - 1e-9:
            return float(k)
    return float(strikes[-1])


def _empty(contracts: int = 0, strikes: int = 0) -> Dict[str, Any]:
    return {
        "definition": DEFINITION,
        "ready": False,
        "range_low": None,
        "range_high": None,
        "vcd_level": None,
        "call_center": None,
        "put_center": None,
        "vcd_bias": 0.0,
        "vcd_width": None,
        "vcd_top3_share": None,
        "max_pain": None,
        "vcd_vs_max_pain": None,
        "total_call_turnover": 0.0,
        "total_put_turnover": 0.0,
        "total_turnover": 0.0,
        "net_turnover": 0.0,
        "contracts": contracts,
        "strikes": strikes,
        "note": _NOTE,
    }


def compute_from_table(
    table: Dict[float, Dict[str, float]], contracts: int = 0
) -> Dict[str, Any]:
    """Pure VCD calculation over an aggregated strike table."""
    if not table:
        return _empty(contracts)
    strikes = sorted(table)
    call_total = sum(table[k]["call_to"] for k in strikes)
    put_total = sum(table[k]["put_to"] for k in strikes)
    nets = {k: table[k]["call_to"] - table[k]["put_to"] for k in strikes}
    weights = {k: abs(v) for k, v in nets.items()}
    turnover_w = {k: table[k]["call_to"] + table[k]["put_to"] for k in strikes}
    w_sum = sum(weights.values())
    total = call_total + put_total
    max_pain = _max_pain(table)
    out = _empty(contracts, len(strikes))
    out.update({
        # The confirmed VCD output: a turnover-based daily range.
        "range_low": _weighted_quantile(strikes, turnover_w, _RANGE_Q),
        "range_high": _weighted_quantile(strikes, turnover_w, 1.0 - _RANGE_Q),
        "total_call_turnover": call_total,
        "total_put_turnover": put_total,
        "total_turnover": total,
        "net_turnover": call_total - put_total,
        "max_pain": max_pain,
        "vcd_bias": (call_total - put_total) / total if total > 0 else 0.0,
        "call_center": sum(k * table[k]["call_to"] for k in strikes) / call_total
        if call_total > 0 else None,
        "put_center": sum(k * table[k]["put_to"] for k in strikes) / put_total
        if put_total > 0 else None,
    })
    if total > 0:
        out["ready"] = True  # range is available whenever turnover exists
    if w_sum <= 0:
        return out  # perfectly balanced Call/Put -> pivot undefined, range fine
    vcd = sum(k * weights[k] for k in strikes) / w_sum
    out.update({
        "vcd_level": vcd,
        "vcd_width": math.sqrt(sum(weights[k] * (k - vcd) ** 2 for k in strikes) / w_sum),
        "vcd_top3_share": sum(sorted(weights.values(), reverse=True)[:3]) / w_sum,
        "vcd_vs_max_pain": vcd - max_pain if max_pain is not None else None,
    })
    return out


def compute(rows: Iterable[Any], **kwargs: Any) -> Dict[str, Any]:
    """Pure VCD calculation over raw contract rows (dict / sqlite Row / object)."""
    table, contracts = strike_table(rows, **kwargs)
    return compute_from_table(table, contracts)


def connect(path: Optional[Path] = None) -> sqlite3.Connection:
    conn = hkex_daily.connect(Path(path) if path else None)
    conn.executescript(SCHEMA)
    # The v1 research table predates the range columns; upgrade in place so a
    # backfill can be re-run without dropping any historical research rows.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(research_vcd)")}
    for name, decl in (("range_low", "REAL"), ("range_high", "REAL")):
        if name not in cols:
            conn.execute(f"ALTER TABLE research_vcd ADD COLUMN {name} {decl}")
    return conn


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def _fetch(conn: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    cur = conn.execute(sql, tuple(args))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _source_table(source: str) -> str:
    if source == "hkex_daily":
        return "option_chain_daily"
    if source == "futu_snapshot":
        return "futu_chain_snapshot"
    raise ValueError(f"unknown VCD source: {source}")


def load_rows(
    conn: sqlite3.Connection,
    d: str,
    expiry: Optional[str] = None,
    source: str = "hkex_daily",
) -> List[Dict[str, Any]]:
    """Read one day's chain as normalised ``{strike, cp, price, volume, oi}`` rows."""
    if source == "hkex_daily":
        sql = ("SELECT strike, cp, oqp_close AS price, volume, oi "
               "FROM option_chain_daily WHERE d=?")
    elif source == "futu_snapshot":
        sql = ("SELECT strike, cp, "
               "CASE WHEN last>0 THEN last "
               "ELSE (COALESCE(bid,0)+COALESCE(ask,0))/2.0 END AS price, "
               "volume, oi FROM futu_chain_snapshot WHERE d=?")
    else:
        raise ValueError(f"unknown VCD source: {source}")
    args: List[Any] = [d]
    if expiry and expiry != ALL_EXPIRY:
        sql += " AND expiry=?"
        args.append(expiry)
    return _fetch(conn, sql, args)


def compute_day(
    conn: sqlite3.Connection,
    d: str,
    expiry: Optional[str] = None,
    source: str = "hkex_daily",
) -> Dict[str, Any]:
    rows = load_rows(conn, d, expiry, source)
    out = compute(rows)
    out.update({"d": d, "expiry": expiry or ALL_EXPIRY, "source": source})
    return out


def save(conn: sqlite3.Connection, rec: Dict[str, Any]) -> None:
    """Write exactly one row into the research table (never any production table)."""
    conn.execute(INSERT_SQL, (
        rec["d"], rec["expiry"], rec["source"], rec["definition"],
        1 if rec.get("ready") else 0,
        rec.get("range_low"), rec.get("range_high"),
        rec.get("vcd_level"), rec.get("call_center"), rec.get("put_center"),
        rec.get("vcd_bias"), rec.get("vcd_width"), rec.get("vcd_top3_share"),
        rec.get("max_pain"), rec.get("vcd_vs_max_pain"),
        rec.get("total_call_turnover"), rec.get("total_put_turnover"),
        rec.get("total_turnover"), rec.get("net_turnover"),
        rec.get("contracts"), rec.get("strikes"), rec.get("note", _NOTE), _now(),
    ))
    conn.commit()


def available_days(conn: sqlite3.Connection, source: str, start: str, end: str) -> List[str]:
    tbl = _source_table(source)
    return [r["d"] for r in _fetch(
        conn, f"SELECT DISTINCT d FROM {tbl} WHERE d BETWEEN ? AND ? ORDER BY d", (start, end)
    )]


def backfill(
    conn: sqlite3.Connection,
    start: Optional[str] = None,
    end: Optional[str] = None,
    *,
    source: str = "hkex_daily",
    expiry: Optional[str] = None,
    by_expiry: bool = False,
    aggregate: bool = True,
) -> Dict[str, Any]:
    """Compute and store VCD research rows for a date range.

    Default: one ``ALL`` (all expiries combined) row per trading day.
    ``expiry='DEC-26'`` restricts to one expiry; ``by_expiry=True`` writes one
    row per expiry as well.  Only ``research_vcd`` is written.
    """
    tbl = _source_table(source)
    if end is None:
        end = _fetch(conn, f"SELECT MAX(d) AS d FROM {tbl}")[0]["d"] or ""
    if start is None:
        start = _fetch(
            conn,
            f"SELECT MAX(d) AS d FROM {tbl} WHERE d <= ?",
            ((datetime.strptime(end, "%Y%m%d") - timedelta(days=30)).strftime("%Y%m%d"),),
        )[0]["d"] or end
    days = available_days(conn, source, start, end)
    written = ready = 0
    errors: List[str] = []
    for d in days:
        targets: List[Optional[str]] = []
        if by_expiry:
            targets += [r["expiry"] for r in _fetch(
                conn, f"SELECT DISTINCT expiry FROM {tbl} WHERE d=? ORDER BY expiry", (d,)
            )]
        if aggregate:
            targets.append(ALL_EXPIRY)
        if expiry:
            targets = [expiry]
        if not targets:
            targets = [ALL_EXPIRY]
        for target in targets:
            try:
                rec = compute_day(conn, d, target, source)
                save(conn, rec)
                written += 1
                ready += 1 if rec["ready"] else 0
            except Exception as exc:  # noqa: BLE001 - one bad day must not abort the run
                errors.append(f"{d}/{target}: {type(exc).__name__}: {str(exc)[:120]}")
    return {
        "source": source, "start": start, "end": end, "days": len(days),
        "written": written, "ready": ready, "errors": errors,
        "definition": DEFINITION,
    }


def coverage(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Small summary for CLI / inspection; reads the research table only."""
    row = conn.execute(
        "SELECT COUNT(*) n, MIN(d) first_day, MAX(d) last_day, "
        "SUM(CASE WHEN ready=1 THEN 1 ELSE 0 END) ready "
        "FROM research_vcd"
    ).fetchone()
    return {"rows": row[0], "first_day": row[1], "last_day": row[2], "ready": row[3] or 0}
