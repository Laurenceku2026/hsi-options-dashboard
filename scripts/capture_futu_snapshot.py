"""CLI / systemd entry point for the Futu close-of-day snapshot."""
from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import futu_snapshot  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default=None, help="YYYYMMDD, defaults to today (HKT)")
    ap.add_argument("--host", default=os.environ.get("FUTU_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("FUTU_PORT", "11111")))
    ap.add_argument("--max-expiries", type=int, default=13)
    ap.add_argument("--pause", type=float, default=0.15)
    args = ap.parse_args()

    result = futu_snapshot.capture_day(
        args.day, host=args.host, port=args.port,
        max_expiries=args.max_expiries, pause=args.pause,
    )
    print(json.dumps(result, ensure_ascii=False), flush=True)
    print("coverage " + json.dumps(futu_snapshot.snapshot_coverage(), ensure_ascii=False), flush=True)
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
