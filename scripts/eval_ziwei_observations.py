"""Measure whether 時辰 / momentum observations add predictive value.

Compares the observed direction from the uploaded CSV with the direction the
v1 forecast model predicted on the same days, and reports the conditional hit
rate of the observation-derived momentum sign. This is a *screening* check:
small samples are reported with their size, never spun as significance.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hsi_dashboard import ziwei_observations  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="", help="optional CSV to import first")
    ap.add_argument("--days", type=int, default=60)
    args = ap.parse_args()

    conn = ziwei_observations.connect()
    try:
        if args.csv:
            rows = ziwei_observations.parse_csv(open(args.csv, encoding="utf-8-sig").read())
            n = ziwei_observations.import_rows(rows, conn=conn)
            print(f"imported {n} rows")
        print(json.dumps(ziwei_observations.observation_lift(conn, args.days),
                         ensure_ascii=False, indent=2))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
