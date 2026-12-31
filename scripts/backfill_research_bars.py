"""Backfill 5-minute historical K-lines into RESEARCH tables only.

Futu keeps ~1 year of 5-minute K-lines for ``HK.HSImain`` (continuous futures,
including the 22:30-03:00 T+1 night session) and ``HK.800000`` (spot index,
day session only).  This lets the shadow v2 candidate be evaluated on dozens of
real trading days immediately instead of waiting months for live samples.

STRICT BOUNDARY: writes only ``research_bar_5m`` / ``research_fill_log``.
It never touches ``daily_forecast_log``, ``futu_night_snapshot`` or
``futu_intraday_snapshot``.  Backfilled bars are historical facts used for
research replay; they are not a substitute for the live capture pipeline.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import shadow_forecast  # noqa: E402

CODES = (shadow_forecast._NIGHT_CODE, shadow_forecast.SPOT_CODE)


def hkt_today() -> date:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).date()


def _ts(time_key: str) -> str:
    """'2026-12-14 09:20:00' -> '202612140920'."""
    s = str(time_key).replace("-", "").replace(":", "").replace(" ", "")
    return s[:12]


def fill_chunk(conn, ctx, code: str, start_d: date, end_d: date,
               max_count: int = 1000) -> dict:
    from futu import AuType, KLType, RET_OK

    s, e = start_d.isoformat(), end_d.isoformat()
    now = shadow_forecast._now()
    try:
        ret, data, _ = ctx.request_history_kline(
            code, ktype=KLType.K_5M, start=s, end=e,
            max_count=max_count, autype=AuType.NONE,
        )
        if ret != RET_OK or data is None:
            return {"rows": 0, "status": "error", "note": str(data)[:160]}
        n = 0
        for r in data.itertuples():
            try:
                close = float(r.close)
            except (TypeError, ValueError):
                continue
            if close <= 0:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO research_bar_5m "
                "(ts,code,open,high,low,close,volume,turnover,filled_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (_ts(str(r.time_key)), code, float(r.open or 0), float(r.high or 0),
                 float(r.low or 0), close, float(r.volume or 0),
                 float(r.turnover or 0), now),
            )
            n += 1
        conn.commit()
        return {"rows": n, "status": "ok", "note": ""}
    except Exception as exc:  # noqa: BLE001 - one bad window must not abort the run
        return {"rows": 0, "status": "error", "note": f"{type(exc).__name__}: {str(exc)[:160]}"}
    finally:
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="", help="YYYY-MM-DD, defaults to --end minus --days")
    ap.add_argument("--end", default="", help="YYYY-MM-DD, defaults to YESTERDAY (HKT)")
    ap.add_argument("--days", type=int, default=120, help="calendar days to cover")
    ap.add_argument("--chunk-days", type=int, default=5)
    ap.add_argument("--pause", type=float, default=0.25)
    ap.add_argument("--code", choices=CODES + ("all",), default="all")
    ap.add_argument("--evaluate", action="store_true", help="run shadow backtest after filling")
    args = ap.parse_args()

    end = datetime.strptime(args.end, "%Y-%m-%d").date() if args.end else hkt_today() - timedelta(days=1)
    start = (datetime.strptime(args.start, "%Y-%m-%d").date()
             if args.start else end - timedelta(days=int(args.days)))
    codes = CODES if args.code == "all" else (args.code,)

    from futu import OpenQuoteContext

    conn = shadow_forecast.connect()
    ctx = OpenQuoteContext(host=os.environ.get("FUTU_HOST", "127.0.0.1"),
                           port=int(os.environ.get("FUTU_PORT", "11111")))
    summary = {}
    try:
        for code in codes:
            total, errors, chunks = 0, 0, 0
            cur = start
            while cur <= end:
                chunk_end = min(cur + timedelta(days=int(args.chunk_days) - 1), end)
                r = fill_chunk(conn, ctx, code, cur, chunk_end)
                total += r["rows"]
                errors += 1 if r["status"] != "ok" else 0
                chunks += 1
                conn.execute(
                    "INSERT OR REPLACE INTO research_fill_log "
                    "(code,start_d,end_d,rows,status,note,filled_at) VALUES (?,?,?,?,?,?,?)",
                    (code, cur.isoformat(), chunk_end.isoformat(), r["rows"],
                     r["status"], r["note"], shadow_forecast._now()),
                )
                conn.commit()
                cur = chunk_end + timedelta(days=1)
                if args.pause:
                    time.sleep(args.pause)
            summary[code] = {"rows": total, "chunks": chunks, "errors": errors}
            print("fill " + json.dumps({"code": code, **summary[code]}, ensure_ascii=False), flush=True)
    finally:
        ctx.close()

    if args.evaluate:
        print("backtest " + json.dumps(shadow_forecast.backtest(conn), ensure_ascii=False), flush=True)
    print("research_bars " + json.dumps(
        dict(conn.execute("SELECT code, COUNT(*) FROM research_bar_5m GROUP BY code").fetchall()),
        ensure_ascii=False), flush=True)
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
