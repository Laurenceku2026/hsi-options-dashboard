"""Rolling retention for the SHARED market dataset (never per-user data).

Policy agreed with the owner:

* Daily / close data (HKEX reports, calendar, ingest log, Futu close chain,
  A/B/X daily snapshots): keep at most ``DEFAULT_YEARS`` years.
* 5-minute intraday bars: 6 months, pruned inside
  ``flow_snapshot.capture_intraday`` (they are ~30x larger than daily rows).
* Cached HKEX report archives are removed on the same 3-year boundary.

Account data is deliberately untouched: ``sim_rulesets``, ``sim_runs``,
``sim_paper_sessions`` / positions / events, billing and usage tables belong
to individual users and are not part of the shared market dataset.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from . import hkex_daily

DEFAULT_YEARS = 3

# (table, date column). Tables are skipped when absent so this works on a
# fresh database before a given capture feature has ever run.
_DAY_TABLES: Tuple[Tuple[str, str], ...] = (
    ("option_chain_daily", "d"),
    ("trading_calendar", "d"),
    ("ingest_log", "d"),
    ("futu_chain_snapshot", "d"),
    ("futu_snapshot_log", "d"),
    ("abx_daily_snapshot", "d"),
    ("abx_daily_log", "d"),
)

_ARCHIVE_RE = re.compile(r"hsio(\d{8})\.htm\.gz$")


def cutoff_day(years: int = DEFAULT_YEARS, now: Optional[datetime] = None) -> str:
    """YYYYMMDD boundary; rows strictly older than this are removed."""
    dt = now or datetime.now(ZoneInfo("Asia/Hong_Kong"))
    return (dt - timedelta(days=int(float(years) * 365.25))).strftime("%Y%m%d")


def _tables(conn) -> set:
    return {str(r[0]) for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}


def preview(years: int = DEFAULT_YEARS, conn=None,
             now: Optional[datetime] = None) -> Dict[str, Any]:
    """Count rows/archives that a prune would remove, without changing anything."""
    own = conn is None
    c = conn or hkex_daily.connect()
    try:
        cut = cutoff_day(years, now)
        existing, counts = _tables(c), {}
        for table, col in _DAY_TABLES:
            if table in existing:
                counts[table] = int(c.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE {col} < ?", (cut,)
                ).fetchone()[0])
        files = _old_archives(cut)
        return {"cutoff": cut, "rows": counts, "archives": files}
    finally:
        if own:
            c.close()


def apply(years: int = DEFAULT_YEARS, conn=None, *, vacuum: bool = False,
          archives: bool = True, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Delete shared market rows older than the retention window.

    ``VACUUM`` is opt-in: SQLite reuses freed pages automatically, so the
    weekly prune never needs a full rewrite (which needs free disk + a lock).
    """
    own = conn is None
    c = conn or hkex_daily.connect()
    try:
        cut = cutoff_day(years, now)
        existing, deleted = _tables(c), {}
        for table, col in _DAY_TABLES:
            if table not in existing:
                continue
            before = c.total_changes
            c.execute(f"DELETE FROM {table} WHERE {col} < ?", (cut,))
            deleted[table] = c.total_changes - before
        c.commit()
        removed_files: List[str] = []
        if archives:
            for p in _old_archives(cut):
                try:
                    p.unlink()
                    removed_files.append(str(p))
                except OSError:
                    pass
        if vacuum:
            c.execute("VACUUM")
        return {"cutoff": cut, "deleted": deleted, "archives_removed": removed_files,
                "vacuum": bool(vacuum)}
    finally:
        if own:
            c.close()


def _old_archives(cut: str) -> List:
    """Archive files whose 8-digit report date is older than the cutoff."""
    root = hkex_daily.archive_dir()
    if not root.exists():
        return []
    out = []
    for p in sorted(root.glob("*/*.gz")):
        m = _ARCHIVE_RE.search(p.name)
        if m and m.group(1) < cut:
            out.append(p)
    return out
