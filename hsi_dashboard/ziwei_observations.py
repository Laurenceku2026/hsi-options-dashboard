"""Structured 時辰 / up-down-momentum observations supplied by the user's friend.

The dashboard has deterministic Zi Wei palace suggestions (``ziwei_auto``) but
no labelled "時辰 -> observed outcome" data. This module stores those human
observations as features + labels, aligned to trading days and (optionally)
5-minute spot bars, so their incremental value can be measured BEFORE any of
them is written into the rule set. Nothing here is used for trading by default.

CSV columns (UTF-8 with BOM is fine):
    d,shichen,outcome,metric,value,note
    d        YYYYMMDD trading day
    shichen  時辰 label, e.g. 子/丑/寅/卯/辰/巳/午/未/申/酉/戌/亥 or 09:30
    outcome  observed result: up / down / flat  (or a numeric point change)
    metric   name of the momentum measurement, e.g. mom_up, mom_dn
    value    numeric value of that measurement
    note     free text (optional)
"""
from __future__ import annotations

import csv
import io
import sqlite3
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

from . import hkex_daily

CSV_COLUMNS = ("d", "shichen", "outcome", "metric", "value", "note")
_DIR_MAP = {"up": 1.0, "down": -1.0, "flat": 0.0,
            "漲": 1.0, "跌": -1.0, "升": 1.0, "平": 0.0}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ziwei_observations (
    d TEXT NOT NULL,
    shichen TEXT NOT NULL,
    outcome TEXT NOT NULL,
    metric TEXT NOT NULL,
    value REAL,
    note TEXT DEFAULT '',
    owner TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (d, shichen, metric, owner)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_ziwei_obs_day ON ziwei_observations (d);
"""


def connect():
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def outcome_value(raw: str) -> Optional[float]:
    key = (raw or "").strip().lower()
    if key in _DIR_MAP:
        return _DIR_MAP[key]
    try:
        v = float(key)
        return 1.0 if v > 0 else (-1.0 if v < 0 else 0.0)
    except ValueError:
        return None


def parse_csv(text: str) -> List[Dict[str, Any]]:
    """Return normalized rows; malformed rows are skipped (never silently guessed)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        return []
    heads = [h.strip().lower() for h in reader.fieldnames]
    if not set(CSV_COLUMNS[:5]).issubset(set(heads)):
        raise ValueError(f"CSV missing columns; need {', '.join(CSV_COLUMNS[:5])}")
    out: List[Dict[str, Any]] = []
    for raw in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        d = "".join(ch for ch in row.get("d", "") if ch.isdigit())
        if len(d) != 8:
            continue
        metric = row.get("metric", "")
        if not metric:
            continue
        try:
            value = float(row.get("value", "") or 0)
        except ValueError:
            continue
        out.append({
            "d": d, "shichen": row.get("shichen", ""), "outcome": row.get("outcome", ""),
            "metric": metric, "value": value, "note": row.get("note", ""),
        })
    return out


def import_rows(rows: Iterable[Dict[str, Any]], *, owner: str = "", conn=None) -> int:
    own = conn is None
    c = conn or connect()
    n = 0
    try:
        for r in rows:
            c.execute(
                """
                INSERT INTO ziwei_observations
                    (d, shichen, outcome, metric, value, note, owner, created_at)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(d, shichen, metric, owner) DO UPDATE SET
                    outcome=excluded.outcome, value=excluded.value,
                    note=excluded.note, created_at=excluded.created_at
                """,
                (r["d"], r["shichen"], r["outcome"], r["metric"], r["value"],
                 r.get("note", ""), owner, _now()),
            )
            n += 1
        c.commit()
        return n
    finally:
        if own:
            c.close()


def daily_features(conn, limit: int = 120, *, owner: str = "") -> List[Dict[str, Any]]:
    """One row per day: momentum score + observed direction from the CSV."""
    sql = ("SELECT d, SUM(value) AS mom_sum, AVG(value) AS mom_avg, "
           "COUNT(*) AS n, GROUP_CONCAT(DISTINCT shichen) AS shichen, "
           "GROUP_CONCAT(DISTINCT outcome) AS outcomes FROM ziwei_observations")
    args: tuple = ()
    if owner:
        sql += " WHERE owner = ?"
        args = (owner,)
    sql += " GROUP BY d ORDER BY d DESC LIMIT ?"
    args = args + (int(limit),)
    rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    for r in rows:
        vals = [outcome_value(x) for x in (r["outcomes"] or "").split(",")]
        vals = [v for v in vals if v is not None]
        r["observed_dir"] = sum(vals) / len(vals) if vals else 0.0
        r["momentum"] = float(r["mom_sum"] or 0.0)
    return list(reversed(rows))


def observation_lift(conn, days: int = 60, *, owner: str = "") -> Dict[str, Any]:
    """Screening check: do 時辰 momentum observations beat the v1 model?

    Pure aggregation (no Streamlit, no CLI printing) so both the scheduled
    evaluation script and the Pro archive panel can reuse it. Small samples
    are reported with their size, never spun as significance.
    """
    # Same schema path as daily_forecast.connect(): the forecast indexes
    # reference intraday tables, so create those first.
    from . import daily_forecast, flow_snapshot
    conn.executescript(flow_snapshot.SCHEMA)
    conn.executescript(daily_forecast.SCHEMA)
    obs = {r["d"]: r for r in daily_features(conn, days, owner=owner)}
    fc = {str(r["d"]): dict(r) for r in conn.execute(
        "SELECT * FROM daily_forecast_log WHERE settled_at IS NOT NULL "
        "ORDER BY d DESC LIMIT ?", (int(days),)).fetchall()}
    common = sorted(set(obs) & set(fc))
    baseline: List[int] = []
    with_obs: List[int] = []
    agree = 0
    for d in common:
        o, f = obs[d], fc[d]
        baseline.append(int(f["dir_hit"] or 0))
        mom_dir = 1 if o["momentum"] > 0 else (-1 if o["momentum"] < 0 else 0)
        pred_dir = {"up": 1, "down": -1, "flat": 0}.get(f["pred_dir"], 0)
        # Actual direction proxy from the settled close error sign.
        err = f["close_err"] or 0
        actual = 1 if err > 0.0015 else (-1 if err < -0.0015 else 0)
        with_obs.append(int(mom_dir == actual))
        agree += int(mom_dir == pred_dir)
    return {
        "observations_total": count(conn, owner=owner),
        "observation_days": len(obs),
        "overlap_days": len(common),
        "forecast_dir_hit": round(sum(baseline) / len(baseline), 3) if baseline else None,
        "momentum_dir_hit": round(sum(with_obs) / len(with_obs), 3) if with_obs else None,
        "momentum_agrees_with_model": agree,
        "note": "Screening only. Need 20-60 settled trading days before treating any lift as real.",
    }


def count(conn, *, owner: str = "") -> int:
    sql = "SELECT COUNT(*) FROM ziwei_observations"
    args: tuple = ()
    if owner:
        sql += " WHERE owner = ?"
        args = (owner,)
    return int(conn.execute(sql, args).fetchone()[0])


SHICHEN = ("子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥")
OUTCOMES = ("up", "down", "flat")


def normalize_row(d, shichen, outcome, metric, value, note="") -> Dict[str, Any]:
    """Validate one hand-entered 時辰 -> 實際結果 record."""
    day = "".join(ch for ch in str(d or "") if ch.isdigit())
    if len(day) != 8:
        raise ValueError("date must be YYYYMMDD")
    label = str(shichen or "").strip()
    if not label:
        raise ValueError("shichen is required")
    res = str(outcome or "").strip().lower()
    if outcome_value(res) is None:
        raise ValueError("outcome must be up/down/flat (or a numeric point change)")
    name = str(metric or "").strip()
    if not name:
        raise ValueError("metric is required")
    try:
        val = float(value)
    except (TypeError, ValueError):
        raise ValueError("value must be numeric")
    return {"d": day, "shichen": label, "outcome": res, "metric": name,
            "value": val, "note": str(note or "").strip()}


def add_observation(*, owner: str = "", conn=None, **fields) -> int:
    """Write one record from the in-app form (same upsert path as CSV import)."""
    return import_rows([normalize_row(**fields)], owner=owner, conn=conn)


def list_rows(conn, *, owner: str = "", limit: int = 300) -> List[Dict[str, Any]]:
    sql = ("SELECT d, shichen, outcome, metric, value, note, owner, created_at "
           "FROM ziwei_observations")
    args: tuple = ()
    if owner:
        sql += " WHERE owner = ?"
        args = (owner,)
    sql += " ORDER BY d DESC, shichen, metric LIMIT ?"
    args = args + (int(limit),)
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def delete_row(conn, *, d, shichen, metric, owner: str = "") -> int:
    cur = conn.execute(
        "DELETE FROM ziwei_observations WHERE d=? AND shichen=? AND metric=? AND owner=?",
        (str(d), str(shichen), str(metric), owner),
    )
    conn.commit()
    return int(cur.rowcount)


def export_csv(rows: Iterable[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    for r in rows:
        w.writerow([r.get(k, "") for k in CSV_COLUMNS])
    return "\ufeff" + buf.getvalue()


def template_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    w.writerow(["20261217", "午", "up", "mom_up", "0.62", "開市後動量偏強"])
    w.writerow(["20261217", "未", "down", "mom_dn", "-0.35", "午後回吐"])
    return buf.getvalue()
