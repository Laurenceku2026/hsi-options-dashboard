"""Zi Wei attribute table: the friend's hand-keyed attributes, made structured.

The friend's hand-drawn chart annotates dates with point targets (225, 226,
227, 228, 229, 230 = 22,500 ... 23,000), 時辰 and other "attributes" he keys
in by hand a month ahead.  This module stores ONE ROW PER (day, shichen,
attribute, owner) on the ECS database, so those labels can later be compared
with the app's published forecast and the settled close.

Nothing here is used for trading.  It is a typed archive + import path, with
the same Pro-only entry rules as ``ziwei_observations``.
"""
from __future__ import annotations

import csv
import io
import sqlite3
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

from . import hkex_daily

CSV_COLUMNS = ("d", "shichen", "palace", "star", "sihua",
               "target_point", "direction", "attribute", "note")

SHICHEN = ("子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥")
PALACES = ("ming", "siblings", "spouse", "children", "wealth", "health",
           "travel", "friends", "career", "property", "fortune", "parents")
SIHUA = ("", "化祿", "化權", "化科", "化忌")
DIRECTIONS = ("up", "down", "flat")
_DIR_MAP = {"up": "up", "down": "down", "flat": "flat",
            "升": "up", "漲": "up", "跌": "down", "平": "flat"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS ziwei_attributes (
    d TEXT NOT NULL,
    shichen TEXT NOT NULL DEFAULT '',
    palace TEXT NOT NULL DEFAULT '',
    star TEXT NOT NULL DEFAULT '',
    sihua TEXT NOT NULL DEFAULT '',
    target_point REAL,
    direction TEXT NOT NULL DEFAULT '',
    attribute TEXT NOT NULL,
    note TEXT DEFAULT '',
    owner TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (d, shichen, attribute, owner)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_ziwei_attr_day ON ziwei_attributes (d);
"""


def connect():
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def normalize_direction(raw: str) -> str:
    key = (raw or "").strip().lower()
    return _DIR_MAP.get(key, _DIR_MAP.get((raw or "").strip(), ""))


def normalize_row(d, shichen="", palace="", star="", sihua="", target_point=0.0,
                  direction="", attribute="", note="") -> Dict[str, Any]:
    """Validate one hand-keyed attribute row; never guess a missing label."""
    day = "".join(ch for ch in str(d or "") if ch.isdigit())
    if len(day) != 8:
        raise ValueError("date must be YYYYMMDD")
    label = str(shichen or "").strip()
    name = str(attribute or "").strip()
    if not name:
        raise ValueError("attribute name is required")
    try:
        target = float(target_point or 0)
    except (TypeError, ValueError):
        raise ValueError("target_point must be numeric")
    if target < 0:
        raise ValueError("target_point must be >= 0")
    return {"d": day, "shichen": label, "palace": str(palace or "").strip(),
            "star": str(star or "").strip(), "sihua": str(sihua or "").strip(),
            "target_point": target, "direction": normalize_direction(direction),
            "attribute": name, "note": str(note or "").strip()}


def parse_csv(text: str) -> List[Dict[str, Any]]:
    """Return normalized rows; malformed rows are skipped, never guessed."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        return []
    heads = [h.strip().lower() for h in reader.fieldnames]
    if not {"d", "attribute"}.issubset(set(heads)):
        raise ValueError("CSV missing columns; need d and attribute")
    out: List[Dict[str, Any]] = []
    for raw in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        try:
            out.append(normalize_row(**{k: row.get(k, "") for k in CSV_COLUMNS}))
        except ValueError:
            continue
    return out


def import_rows(rows: Iterable[Dict[str, Any]], *, owner: str = "", conn=None) -> int:
    own = conn is None
    c = conn or connect()
    n = 0
    try:
        for r in rows:
            c.execute(
                """
                INSERT INTO ziwei_attributes
                    (d, shichen, palace, star, sihua, target_point, direction,
                     attribute, note, owner, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(d, shichen, attribute, owner) DO UPDATE SET
                    palace=excluded.palace, star=excluded.star,
                    sihua=excluded.sihua, target_point=excluded.target_point,
                    direction=excluded.direction, note=excluded.note,
                    created_at=excluded.created_at
                """,
                (r["d"], r["shichen"], r["palace"], r["star"], r["sihua"],
                 r["target_point"], r["direction"], r["attribute"],
                 r.get("note", ""), owner, _now()),
            )
            n += 1
        c.commit()
        return n
    finally:
        if own:
            c.close()


def add_attribute(*, owner: str = "", conn=None, **fields) -> int:
    return import_rows([normalize_row(**fields)], owner=owner, conn=conn)


def list_rows(conn, *, owner: str = "", limit: int = 500) -> List[Dict[str, Any]]:
    sql = ("SELECT d, shichen, palace, star, sihua, target_point, direction, "
           "attribute, note, owner, created_at FROM ziwei_attributes")
    args: tuple = ()
    if owner:
        sql += " WHERE owner = ?"
        args = (owner,)
    sql += " ORDER BY d DESC, shichen, attribute LIMIT ?"
    args = args + (int(limit),)
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def count(conn, *, owner: str = "") -> int:
    sql = "SELECT COUNT(*) FROM ziwei_attributes"
    args: tuple = ()
    if owner:
        sql += " WHERE owner = ?"
        args = (owner,)
    return int(conn.execute(sql, args).fetchone()[0])


def delete_row(conn, *, d, shichen, attribute, owner: str = "") -> int:
    cur = conn.execute(
        "DELETE FROM ziwei_attributes WHERE d=? AND shichen=? AND attribute=? AND owner=?",
        (str(d), str(shichen), str(attribute), owner),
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
    w.writerow(["20261223", "午", "wealth", "紫微", "化祿", 22800, "up",
                "流日目標", "一個月前算出 12/23 到 228"])
    w.writerow(["20261226", "辰", "career", "天府", "化權", 23000, "up",
                "流日目標", "12/26 目標 230"])
    return buf.getvalue()


def target_path(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One point per day (mean of that day's hand-keyed targets), oldest first."""
    by_day: Dict[str, List[float]] = {}
    for r in rows:
        v = float(r.get("target_point") or 0)
        if v > 0:
            by_day.setdefault(str(r["d"]), []).append(v)
    return [{"d": d, "target_point": sum(v) / len(v), "n": len(v)}
            for d, v in sorted(by_day.items())]
