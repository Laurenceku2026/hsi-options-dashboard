"""Backfill / daily ingestion of HKEX HSI options daily market reports.

Examples:
    python scripts/fetch_hkex_history.py --start 20251002 --end 20261215
    python scripts/fetch_hkex_history.py --daily
    python scripts/fetch_hkex_history.py --daily --dry-run

The report is only available for a rolling ~14 month window, so backfill once
and then keep ingesting daily.  ``data_retention`` caps the DB rows and these
cached archives at 3 years (weekly / daily A-B-X run), so disk use stays bounded.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import hkex_daily as hd  # noqa: E402

DEFAULT_START = "20251002"


def today_hkt() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d")


def date_range(start: str, end: str):
    d = datetime.strptime(start, "%Y%m%d").date()
    last = datetime.strptime(end, "%Y%m%d").date()
    while d <= last:
        yield d.strftime("%Y%m%d")
        d += timedelta(days=1)


def already_done(conn) -> tuple[set, set]:
    ingested = {r[0] for r in conn.execute("SELECT d FROM ingest_log WHERE status='ok'")}
    calendar = {r[0] for r in conn.execute("SELECT d FROM trading_calendar")}
    return ingested, calendar


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=DEFAULT_START)
    ap.add_argument("--end", default="")
    ap.add_argument("--daily", action="store_true", help="only ingest the latest day")
    ap.add_argument("--delay", type=float, default=0.35)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="re-fetch days already ingested")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=1, help="parallel HTTP fetches (DB writes stay serial)")
    args = ap.parse_args()

    end = args.end or today_hkt()
    if args.daily:
        # The final report can be published after 18:30.  Retry the last few
        # days each run so a late report is not mistaken for a holiday.
        end_date = datetime.strptime(end, "%Y%m%d").date()
        days = [(end_date - timedelta(days=n)).strftime("%Y%m%d") for n in range(3, -1, -1)]
    else:
        days = list(date_range(args.start, end))
    print(f"db={hd.db_path()}  archive={hd.archive_dir()}", flush=True)
    print(f"window {days[0]} .. {days[-1]}  ({len(days)} calendar days)", flush=True)

    conn = hd.connect()
    ingested, calendar = already_done(conn)
    todo = [d for d in days if args.force or (d not in ingested and d not in calendar)]
    if args.limit:
        todo = todo[: args.limit]
    print(f"to fetch: {len(todo)} (skipped {len(days) - len(todo)} already known)", flush=True)
    if args.dry_run:
        conn.close()
        return 0

    stats = {"ok": 0, "non-trading": 0, "pending": 0, "error": 0}
    started = time.time()

    def fetch_one(day: str):
        try:
            body = hd.fetch_report(day)
            return day, ("non-trading", None) if body is None else ("ok", body)
        except Exception as exc:  # noqa: BLE001
            return day, ("error", exc)

    def handle(day: str, outcome) -> None:
        kind, payload = outcome
        if kind == "error":
            stats["error"] += 1
            print(f"  ERROR {day}: {payload}", flush=True)
            return
        try:
            if kind == "non-trading":
                # A report for a very recent day may simply not be published
                # yet; leave it out of the calendar so the next run retries.
                if day >= (datetime.strptime(end, "%Y%m%d") - timedelta(days=3)).strftime("%Y%m%d"):
                    stats["pending"] += 1
                    print(f"  PENDING {day}: report not published yet", flush=True)
                else:
                    hd.mark_non_trading(day)
                    stats["non-trading"] += 1
            else:
                hd.ingest_day(day, raw=payload)
                stats["ok"] += 1
        except Exception as exc:  # noqa: BLE001
            stats["error"] += 1
            print(f"  ERROR {day} (ingest): {exc}", flush=True)

    def progress(i: int, day: str) -> None:
        if i % 20 == 0 or i == len(todo):
            print(
                f"  [{i}/{len(todo)}] {day}  ok={stats['ok']} "
                f"non-trading={stats['non-trading']} pending={stats['pending']} "
                f"error={stats['error']} "
                f"elapsed={round(time.time()-started)}s",
                flush=True,
            )

    if args.workers > 1:
        # HTTP in parallel; all parsing / SQLite writes stay on this thread.
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for i, (day, outcome) in enumerate(pool.map(fetch_one, todo), 1):
                handle(day, outcome)
                progress(i, day)
    else:
        for i, day in enumerate(todo, 1):
            handle(day, fetch_one(day)[1])
            progress(i, day)
            if args.delay and i < len(todo):
                time.sleep(args.delay)

    conn.close()
    cov = hd.coverage()
    print("=== coverage", cov, flush=True)
    print("=== stats", stats, "elapsed", round(time.time() - started), "s", flush=True)
    return 1 if stats["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
