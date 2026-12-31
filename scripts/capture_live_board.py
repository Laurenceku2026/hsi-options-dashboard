"""systemd entry: the SINGLE writer of the shared live-board snapshot.

Runs the Futu fetch + OIC / walls / resonance computation once and publishes
the finished DashboardData.  Every Streamlit session reads that snapshot
instead of opening its own OpenQuoteContext.  See hsi_dashboard/live_board.py.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import flow_snapshot, live_board  # noqa: E402
from hsi_dashboard.history_store import (  # noqa: E402
    oi_for_date,
    previous_trading_day_key,
    save_today_snapshot,
)
from hsi_dashboard.market_pipeline import load_dashboard_data  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("FUTU_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("FUTU_PORT", "11111")))
    ap.add_argument("--jitter", type=float, default=8.0,
                    help="spread the 60s runs away from the 5-minute capture timer")
    ap.add_argument("--force", action="store_true",
                    help="ignore session / 5-minute-boundary checks and fetch now")
    args = ap.parse_args()

    if args.jitter > 0 and not args.force:
        time.sleep(random.uniform(0, args.jitter))

    now = flow_snapshot.hkt_now()
    in_session = (flow_snapshot.in_trading_session(now)
                  or flow_snapshot.in_night_session(now))
    # The 5-minute intraday timer issues up to 13 get_option_chain calls within
    # ~3s of each HH:00/HH:05 boundary.  Do not compete with that burst.
    on_boundary = now.minute % 5 == 0 and now.second < 45

    with live_board.single_flight() as acquired:
        if not acquired:
            print(json.dumps({"status": "busy", "at": now.strftime("%H:%M:%S")}), flush=True)
            return 0
        if (not in_session or on_boundary) and not args.force:
            if live_board.touch_snapshot():
                print(json.dumps({
                    "status": "keep_alive",
                    "in_session": in_session,
                    "on_boundary": on_boundary,
                    "meta": live_board.snapshot_meta(),
                }, ensure_ascii=False), flush=True)
                return 0

        prev_key = previous_trading_day_key()
        prev_oi = oi_for_date(prev_key) if prev_key else None
        try:
            data = load_dashboard_data(
                args.host, args.port, use_mock=False, prev_oi=prev_oi
            )
        except Exception as exc:  # never let the systemd unit go failed
            live_board.log_run("capture_exception", str(exc)[:250])
            live_board.touch_snapshot()
            print(json.dumps({"status": "exception", "error": str(exc)[:250]}), flush=True)
            return 0

        if data.err:
            live_board.log_run("capture_error", str(data.err)[:250])
            live_board.touch_snapshot()  # keep the last good board readable
            snap_day = None
        else:
            live_board.write_snapshot(data)
            live_board.log_run("capture_ok", f"fetched_at={data.fetched_at}")
            # OI snapshots used to be written by every browser session.  With
            # the shared board there is exactly one writer, so no read-modify-
            # write race on data/oi_snapshots.json under concurrent users.
            snap_day = None
            try:
                oi = {}
                for df in data.processed:
                    if "code" not in df.columns or "open_interest" not in df.columns:
                        continue
                    for _, row in df.iterrows():
                        oi[str(row["code"])] = float(row["open_interest"])
                if oi:
                    snap_day = save_today_snapshot(oi)
            except Exception as exc:
                live_board.log_run("oi_snapshot_error", str(exc)[:250])
        print(json.dumps({
            "status": "error" if data.err else "ok",
            "fetched_at": data.fetched_at,
            "spot": data.spot,
            "boards": len(data.boards),
            "chains": len(data.chains),
            "oi_snapshot": snap_day,
            "error": data.err,
            "meta": live_board.snapshot_meta(),
        }, ensure_ascii=False), flush=True)
    # Always 0: a failed OpenD must not put the timer unit into failed state.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
