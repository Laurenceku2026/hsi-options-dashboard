"""Backfill / settle / replay the OI x A/B/X range research arm.

    python scripts/eval_oi_range.py --days 180 --show

Research only: writes ``research_oi_range`` (and nothing else).  The
production forecast keeps its v1 band unless ``HSI_DAILY_RANGE_SOURCE=oi_ab``
is set explicitly.  A version is only a candidate until its walk-forward
replay clears the app's sample threshold.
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

from hsi_dashboard import oi_range  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="")
    ap.add_argument("--end", default="")
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--lookback", type=int, default=oi_range.LOOKBACK)
    ap.add_argument("--model", default=oi_range.MODEL_V0)
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()

    conn = oi_range.connect()
    try:
        end = args.end.replace("-", "") or (
            conn.execute("SELECT MAX(d) FROM option_chain_daily").fetchone()[0] or "")
        if not end:
            print(json.dumps({"error": "no chain data"}))
            return 1
        start = args.start.replace("-", "") or (
            datetime.strptime(end, "%Y%m%d") - timedelta(days=args.days)
        ).strftime("%Y%m%d")
        print("backfill " + json.dumps(
            oi_range.backfill(conn, start, end, model=args.model, lookback=args.lookback),
            ensure_ascii=False), flush=True)
        print("settle " + json.dumps(oi_range.settle_pending(conn, model=args.model),
                                     ensure_ascii=False), flush=True)
        print("evaluate " + json.dumps(oi_range.evaluate(conn, model=args.model),
                                       ensure_ascii=False), flush=True)
        print("compare " + json.dumps(oi_range.compare(conn), ensure_ascii=False), flush=True)
        print("coverage " + json.dumps(oi_range.coverage(conn), ensure_ascii=False), flush=True)
        if args.show:
            cur = conn.execute(
                "SELECT d,range_low,range_high,ab_bias,corr,range_cover,range_hit "
                "FROM research_oi_range WHERE model=? ORDER BY d DESC LIMIT 5", (args.model,)
            )
            cols = [c[0] for c in cur.description]
            print("sample " + json.dumps([dict(zip(cols, r)) for r in cur.fetchall()],
                                        ensure_ascii=False), flush=True)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
