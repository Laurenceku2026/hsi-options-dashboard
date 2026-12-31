"""Regression tests for the shared live-board snapshot (multi-user steps 0+1)."""
from __future__ import annotations

import os
import sys
import tempfile
import time

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi-live-board-")
os.environ["HSI_LIVE_BOARD_DB"] = os.path.join(_TMP, "live_board.sqlite3")

from hsi_dashboard import live_board, market_pipeline  # noqa: E402
from hsi_dashboard.algorithm import detect_resonance  # noqa: E402
from hsi_dashboard.market_pipeline import DashboardData  # noqa: E402

PASSED = 0


def check(cond, label):
    global PASSED
    assert cond, label
    PASSED += 1
    print("PASS " + label)


def _reset():
    p = str(live_board.db_path())
    for suffix in ("", ".lock", "-wal", "-shm"):
        try:
            os.remove(p + suffix)
        except OSError:
            pass


def _data(spot=24500.0, err=None, at="2026-12-27 15:00:01"):
    return DashboardData(
        spot=spot,
        boards=[],
        chains=[pd.DataFrame({"code": ["HK.1"], "strike_price": [24500.0]})],
        processed=[pd.DataFrame({"code": ["HK.1"], "delta_oi": [12.0]})],
        walls_list=[],
        resonance=detect_resonance([]),
        kline=pd.DataFrame({"close": [24500.0]}),
        err=err,
        fetched_at=at,
        endpoint="127.0.0.1:11111",
    )


def test_round_trip():
    _reset()
    check(live_board.read_snapshot() is None, "empty store returns no snapshot")
    d = _data()
    live_board.write_snapshot(d)
    got = live_board.read_snapshot()
    check(got is not None, "written snapshot is readable")
    check(got.spot == 24500.0, "spot survived pickling")
    check(got.fetched_at == d.fetched_at, "fetched_at survived pickling")
    check(list(got.processed[0]["delta_oi"]) == [12.0], "computed frames survived pickling")
    meta = live_board.snapshot_meta()
    check(meta["available"] and meta["status"] == "ok", "meta reports healthy board")
    check(meta["bytes"] > 0 and meta["age"] < 5, "meta reports payload size and age")
    print("RESULT round trip: shared DashboardData is a single compressed SQLite row")


def test_overwrite_is_single_row():
    _reset()
    live_board.write_snapshot(_data(spot=24000.0))
    live_board.write_snapshot(_data(spot=25000.0))
    got = live_board.read_snapshot()
    check(got.spot == 25000.0, "newest capture replaces the old one")
    conn = live_board.connect()
    try:
        n = conn.execute("SELECT COUNT(*) FROM live_board").fetchone()[0]
    finally:
        conn.close()
    check(n == 1, "exactly one shared row, no per-user rows")


def test_ttl_and_error_status():
    _reset()
    live_board.write_snapshot(_data())
    conn = live_board.connect()
    try:
        conn.execute("UPDATE live_board SET ts = ? WHERE id = 1", (time.time() - 1000,))
        conn.commit()
    finally:
        conn.close()
    check(live_board.read_snapshot() is None, "expired snapshot is rejected")
    check(live_board.read_snapshot(max_age=9999) is not None, "explicit long TTL accepted")
    live_board.write_snapshot(_data(err="OpenD down"), status="error")
    check(live_board.read_snapshot(max_age=9999) is None, "error snapshot is not served to users")
    check(not live_board.touch_snapshot(), "touch refuses a non-ok snapshot")
    print("RESULT ttl/status: stale and failed captures never become the live board")


def test_touch_keep_alive():
    _reset()
    live_board.write_snapshot(_data(at="2026-12-27 15:00:01"))
    conn = live_board.connect()
    try:
        conn.execute("UPDATE live_board SET ts = ? WHERE id = 1", (time.time() - 100,))
        conn.commit()
    finally:
        conn.close()
    check(live_board.read_snapshot(max_age=60) is None, "aged snapshot is stale before touch")
    check(live_board.touch_snapshot(), "touch refreshed the timestamp")
    got = live_board.read_snapshot(max_age=60)
    check(got is not None, "touched snapshot becomes readable again")
    check(got.fetched_at == "2026-12-27 15:00:01", "touch keeps the real capture time")


def test_direct_interval_is_global():
    _reset()
    check(live_board.can_direct_fetch(), "first fallback fetch is allowed")
    live_board.mark_direct_fetch()
    check(not live_board.can_direct_fetch(), "a second process cannot immediately fetch")
    live_board.MIN_DIRECT_INTERVAL = 0.0
    check(live_board.can_direct_fetch(), "interval is configurable")
    live_board.MIN_DIRECT_INTERVAL = 30.0


def test_single_flight_is_exclusive():
    _reset()
    with live_board.single_flight(wait=0.0) as first:
        check(first is True, "first caller acquires the single-flight lock")
        with live_board.single_flight(wait=0.0) as second:
            check(second is False, "concurrent caller cannot start a second fetch")
    with live_board.single_flight(wait=0.0) as third:
        check(third is True, "lock released after the fetch finishes")


def test_front_end_reads_shared_snapshot():
    _reset()
    live_board.write_snapshot(_data(spot=26000.0))
    # allow_direct=False makes any OpenD call a test failure: the front end
    # must be satisfied by the shared board alone.
    got = market_pipeline.load_display_data(
        "127.0.0.1", 11111, use_mock=False, prev_oi=None, allow_direct=False
    )
    check(got.err is None, "front end got a healthy board without a direct fetch")
    check(got.spot == 26000.0, "front end shows exactly the writer's data")
    check(got.fetched_at == "2026-12-27 15:00:01", "front end shows the shared capture time")


def test_no_snapshot_and_no_direct_is_graceful():
    _reset()
    got = market_pipeline.load_display_data(
        "127.0.0.1", 11111, use_mock=False, prev_oi=None, allow_direct=False
    )
    check(got.err is not None and "共享" in got.err, "clear error instead of a crash")
    check(got.chains == [], "unavailable state is an empty dashboard")


def test_fallback_single_fetch_writes_shared_board():
    _reset()
    live_board.MIN_DIRECT_INTERVAL = 0.0
    calls = []
    real = market_pipeline.load_dashboard_data

    def fake(host, port, *, use_mock, prev_oi):
        calls.append((host, port, use_mock))
        return _data(spot=27000.0, at="2026-12-27 15:01:00")

    market_pipeline.load_dashboard_data = fake
    try:
        got = market_pipeline.load_display_data(
            "127.0.0.1", 11111, use_mock=False, prev_oi=None
        )
    finally:
        market_pipeline.load_dashboard_data = real
        live_board.MIN_DIRECT_INTERVAL = 30.0
    check(len(calls) == 1, "exactly one direct fetch in fallback mode")
    check(got.spot == 27000.0, "fallback result returned to the caller")
    check(live_board.read_snapshot() is not None,
          "fallback published its result for every other user")
    check(not live_board.can_direct_fetch(), "global interval now blocks a second fetch")


def test_mock_mode_unchanged():
    _reset()
    calls = []
    real = market_pipeline.load_dashboard_data

    def fake(host, port, *, use_mock, prev_oi):
        calls.append(use_mock)
        return _data(spot=100.0)

    market_pipeline.load_dashboard_data = fake
    try:
        got = market_pipeline.load_display_data(
            "127.0.0.1", 11111, use_mock=True, prev_oi=None, allow_direct=False
        )
    finally:
        market_pipeline.load_dashboard_data = real
    check(calls == [True], "mock/AppTest mode keeps the in-process fetch")
    check(got.spot == 100.0, "mock data unaffected by the shared layer")


def test_front_end_no_direct_opend():
    s = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    check("load_display_data" in s, "app.py uses the shared display entry")
    check("load_dashboard_data(" not in s, "app.py no longer calls the writer path directly")
    check("_DASHBOARD_LOAD_KEY" in s, "manual refresh has a debounce")
    check("save_today_snapshot(all_codes)" not in s,
          "front end no longer writes the shared OI snapshot file")
    cap = open(os.path.join(ROOT, "scripts/capture_live_board.py"), encoding="utf-8").read()
    check("save_today_snapshot(oi)" in cap, "single writer persists OI snapshots")
    check("single_flight()" in cap, "capture unit takes the same cross-process lock")


if __name__ == "__main__":
    test_round_trip()
    test_overwrite_is_single_row()
    test_ttl_and_error_status()
    test_touch_keep_alive()
    test_direct_interval_is_global()
    test_single_flight_is_exclusive()
    test_front_end_reads_shared_snapshot()
    test_no_snapshot_and_no_direct_is_graceful()
    test_fallback_single_fetch_writes_shared_board()
    test_mock_mode_unchanged()
    test_front_end_no_direct_opend()
    print(f"ALL PASS ({PASSED} checks)")
