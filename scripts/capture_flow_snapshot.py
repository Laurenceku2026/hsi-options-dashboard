"""CLI / systemd entry point for A/B/X daily and 5-minute chain snapshots."""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import flow_snapshot  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("abx", "intraday", "night", "both"), default="both")
    ap.add_argument("--day", default=None, help="YYYYMMDD for abx, defaults to today (HKT)")
    ap.add_argument("--host", default=os.environ.get("FUTU_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("FUTU_PORT", "11111")))
    ap.add_argument("--max-expiries", type=int, default=13)
    ap.add_argument("--max-contracts", type=int, default=600)
    ap.add_argument("--num", type=int, default=1000, help="ticks per contract for abx")
    ap.add_argument("--pause", type=float, default=0.15)
    ap.add_argument("--force", action="store_true", help="capture intraday outside market hours")
    ap.add_argument("--no-paper", action="store_true", help="skip the paper-session runner")
    args = ap.parse_args()

    out = {}
    if args.mode in ("abx", "both"):
        out["abx"] = flow_snapshot.capture_abx_day(
            args.day, host=args.host, port=args.port,
            max_expiries=args.max_expiries, max_contracts=args.max_contracts, num=args.num,
        )
        print("abx " + json.dumps(out["abx"], ensure_ascii=False), flush=True)
    if args.mode in ("intraday", "both"):
        out["intraday"] = flow_snapshot.capture_intraday(
            host=args.host, port=args.port, max_expiries=args.max_expiries,
            max_contracts=args.max_contracts, pause=args.pause, force=args.force,
        )
        print("intraday " + json.dumps(out["intraday"], ensure_ascii=False), flush=True)
        # Same 5-min timer also covers the T+1 night futures session: when the
        # day-session capture is off_session, try one night bar instead.
        if out["intraday"].get("status") == "off_session":
            out["night"] = flow_snapshot.capture_night(host=args.host, port=args.port)
            print("night " + json.dumps(out["night"], ensure_ascii=False), flush=True)
    if args.mode == "night":
        out["night"] = flow_snapshot.capture_night(
            host=args.host, port=args.port, force=args.force)
        print("night " + json.dumps(out["night"], ensure_ascii=False), flush=True)
    print("coverage " + json.dumps(flow_snapshot.coverage(), ensure_ascii=False), flush=True)

    # The daily A/B/X run also enforces the 3-year cap on shared daily data.
    if args.mode in ("abx", "both"):
        from hsi_dashboard import data_retention
        print("retention " + json.dumps(data_retention.apply(), ensure_ascii=False), flush=True)

    if not args.no_paper and out.get("intraday", {}).get("status") == "ok":
        from hsi_dashboard import paper_engine, store
        runs = paper_engine.tick_all(allowed=set(store.pro_owners()))
        print("paper " + json.dumps(runs, ensure_ascii=False), flush=True)

    # Status is persisted in the log tables; a failed OpenD must not put the
    # systemd unit into failed state (the next 5-minute bar simply retries).
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
