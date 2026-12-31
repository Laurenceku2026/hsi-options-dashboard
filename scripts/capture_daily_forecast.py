"""Daily forecast timer: predict before the open, settle after the close.

Modes:
  --mode preopen          write today's forecast (T-1 data only, no look-ahead)
  --mode settle           settle today's and any older unsettled forecasts
  --mode evaluate         print the current hit-rate summary
  --mode shadow-evaluate  print the v1-vs-v2 shadow comparison
  --mode shadow-backtest  replay both arms over backfilled research bars
  --mode horizon          write today's month/quarter/year revision vintages
  --mode horizon-settle   settle passed horizon targets
  --day YYYYMMDD          override the target day (useful for backfill)
  --force                 deliberately recompute an already-published band

The production v1 path is unchanged.  The research shadow runs in isolated
try/except blocks so a research-table problem can never break the live timer.
No LLM calls, no new resident process: a oneshot systemd service.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hsi_dashboard import daily_forecast, horizon_forecast, shadow_forecast  # noqa: E402


def hkt_today() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d")


def _shadow_safe(label: str, fn, *args):
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001 - research must never break the timer
        return {"status": "shadow_error", "label": label,
                "note": f"{type(exc).__name__}: {str(exc)[:180]}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("preopen", "settle", "evaluate",
                                       "shadow-evaluate", "shadow-backtest",
                                       "horizon", "horizon-settle"),
                    default="preopen")
    ap.add_argument("--day", default="")
    ap.add_argument("--force", action="store_true",
                    help="recompute today's pre-open band (default: keep the morning lock)")
    args = ap.parse_args()
    d = args.day or hkt_today()
    conn = daily_forecast.connect()
    try:
        if args.mode == "preopen":
            # The timer runs every calendar day; HKEX publishes a final report
            # only on trading days.  Do not publish a forecast for weekends /
            # holidays (that used to leave phantom rows in the daily path).
            if not daily_forecast.is_trading_day(conn, d):
                print(json.dumps({"d": d, "status": "non_trading_day"},
                                 ensure_ascii=False))
                return 0
            r = daily_forecast.predict(conn, d, force=args.force)
            print(json.dumps(r, ensure_ascii=False))
            print("shadow " + json.dumps(
                _shadow_safe("predict", shadow_forecast.predict, conn, d), ensure_ascii=False))
            print("horizon " + json.dumps(
                _shadow_safe("horizon-update", horizon_forecast.update, conn, d),
                ensure_ascii=False))
        elif args.mode == "settle":
            days = daily_forecast.pending_settlements(conn, 30)
            if d not in days:
                days.append(d)
            out = [daily_forecast.settle(conn, x) for x in days]
            print(json.dumps(out, ensure_ascii=False))
            print("shadow " + json.dumps(
                [_shadow_safe("settle", shadow_forecast.settle, conn, x) for x in days],
                ensure_ascii=False))
            print("horizon-settle " + json.dumps(
                _shadow_safe("horizon-settle", horizon_forecast.settle, conn, d),
                ensure_ascii=False))
        elif args.mode == "evaluate":
            print(json.dumps(daily_forecast.evaluate(conn), ensure_ascii=False))
        elif args.mode == "horizon":
            print(json.dumps(horizon_forecast.update(conn, d), ensure_ascii=False))
        elif args.mode == "horizon-settle":
            print(json.dumps(horizon_forecast.settle(conn, d), ensure_ascii=False))
        elif args.mode == "shadow-evaluate":
            print(json.dumps(shadow_forecast.evaluate(conn), ensure_ascii=False))
        else:
            print(json.dumps(shadow_forecast.backtest(conn), ensure_ascii=False))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
