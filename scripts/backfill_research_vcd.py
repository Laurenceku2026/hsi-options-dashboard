"""Backfill the VCD research field into ``research_vcd`` only.

Usage (from project root, with the project .venv)::

    python scripts/backfill_research_vcd.py --days 120 --show
    python scripts/backfill_research_vcd.py --start 20261201 --end 20261215 \
        --source hkex_daily --expiry DEC-26 --by-expiry --show

STRICT BOUNDARY: writes only the research table.  No production rules,
forecasts, signals or public pages are touched.  VCD is an inferred working
definition (``inferred-turnover-pivot-v1``); the full name still needs
confirmation before it can graduate from research.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import vcd_research  # noqa: E402


def _day(s: str) -> str:
    return str(s).replace("-", "").strip()[:8]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="", help="YYYYMMDD, defaults to --end minus --days")
    ap.add_argument("--end", default="", help="YYYYMMDD, defaults to last day in the chain table")
    ap.add_argument("--days", type=int, default=120, help="calendar days to cover")
    ap.add_argument("--source", choices=vcd_research.SOURCES, default="hkex_daily")
    ap.add_argument("--expiry", default="", help="e.g. DEC-26; default combines all expiries")
    ap.add_argument("--by-expiry", action="store_true", help="also write one row per expiry")
    ap.add_argument("--no-aggregate", action="store_true", help="skip the ALL-expiry combined row")
    ap.add_argument("--show", action="store_true", help="print the last 5 computed rows")
    args = ap.parse_args()

    conn = vcd_research.connect()
    try:
        tbl = vcd_research._source_table(args.source)
        last = conn.execute(f"SELECT MAX(d) FROM {tbl}").fetchone()[0] or ""
        end = _day(args.end) or last
        if not end:
            print(json.dumps({"error": "no chain data available"}, ensure_ascii=False))
            return 1
        start = _day(args.start) or (
            datetime.strptime(end, "%Y%m%d") - timedelta(days=args.days)
        ).strftime("%Y%m%d")
        result = vcd_research.backfill(
            conn, start, end,
            source=args.source,
            expiry=args.expiry or None,
            by_expiry=args.by_expiry,
            aggregate=not args.no_aggregate,
        )
        print("backfill " + json.dumps(result, ensure_ascii=False), flush=True)
        print("coverage " + json.dumps(vcd_research.coverage(conn), ensure_ascii=False), flush=True)
        if args.show:
            cur = conn.execute(
                "SELECT d,expiry,ready,range_low,range_high,vcd_level,vcd_bias,"
                "max_pain,vcd_vs_max_pain,total_turnover,contracts FROM research_vcd "
                "WHERE source=? ORDER BY d DESC, expiry LIMIT 5", (args.source,)
            )
            cols = [c[0] for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            print("sample " + json.dumps(rows, ensure_ascii=False), flush=True)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
