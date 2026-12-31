"""Research-shadow tests: night attribution, T+1 discipline, v1/v2 comparison."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_DB = os.path.join(tempfile.mkdtemp(prefix="hsi-shadow-"), "research.sqlite3")
os.environ["HSI_MARKET_DB_PATH"] = _DB

from hsi_dashboard import daily_forecast, flow_snapshot, shadow_forecast  # noqa: E402

SPOT = shadow_forecast.SPOT_CODE
NIGHT = shadow_forecast._NIGHT_CODE


def _ts(day: date, hh: int, mm: int) -> str:
    return day.strftime("%Y%m%d") + f"{hh:02d}{mm:02d}"


def _trading_days(n: int):
    out, cur = [], date(2026, 9, 1)
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _bar(conn, ts, code, o, hi, lo, c):
    conn.execute(
        "INSERT OR REPLACE INTO research_bar_5m "
        "(ts,code,open,high,low,close,volume,turnover,filled_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (ts, code, o, hi, lo, c, 100.0, 1000.0, "2026-12-18T00:00:00+08:00"),
    )


def _seed(conn, days):
    """Day-session spot bars + a 22:30-03:00 night session before each day."""
    for i, d in enumerate(days):
        base = 22000.0 + i * 12.0
        for hh, mm, close in ((9, 30, base), (12, 0, base + 30), (16, 0, base + 10)):
            _bar(conn, _ts(d, hh, mm), SPOT, close, close + 18, close - 14, close)
        prev = d - timedelta(days=1)
        # The first backfilled day has no preceding evening session in the
        # research window; later days get Sun-Thu evening bars (Friday night
        # bars belong to Monday via night_session_day's weekday roll).
        eve = prev if i > 0 and prev.weekday() < 5 and d.weekday() < 5 and (d - prev).days == 1 else None
        if eve is None:
            continue
        nb = base + 60.0
        _bar(conn, _ts(eve, 22, 30), NIGHT, nb - 20, nb - 10, nb - 25, nb - 20)
        _bar(conn, _ts(eve, 23, 0), NIGHT, nb, nb + 12, nb - 8, nb)
        _bar(conn, _ts(d, 2, 0), NIGHT, nb + 15, nb + 30, nb + 5, nb + 15)
        _bar(conn, _ts(d, 3, 0), NIGHT, nb + 25, nb + 40, nb + 20, nb + 25)
    conn.commit()


def _fresh():
    conn = daily_forecast.connect()  # also creates abx_daily_snapshot
    conn.executescript(shadow_forecast.SCHEMA)
    return conn


def test_night_attribution():
    conn = _fresh()
    days = _trading_days(8)
    _seed(conn, days)
    n = shadow_forecast.night_for_day(conn, days[3].strftime("%Y%m%d"))
    assert n["bars"] == 4, n
    assert n["first"] < n["last"] and n["last_ts"].endswith("0300"), n
    assert abs(n["change_pts"] - 45.0) < 1e-6, n
    # A day with no preceding evening session must have no night bars.
    assert shadow_forecast.night_for_day(conn, days[0].strftime("%Y%m%d"))["bars"] == 0
    print("PASS night bars attributed to the next trading day (22:30 -> 03:00)")
    conn.close()


def test_t1_discipline_and_arm_equivalence():
    conn = _fresh()
    days = _trading_days(25)
    _seed(conn, days)
    d = days[10].strftime("%Y%m%d")
    f = shadow_forecast.build_features(conn, d)
    assert f["anchor_day"] == days[9].strftime("%Y%m%d"), f["anchor_day"]
    assert f["last_close"] == 22000.0 + 9 * 12.0 + 10, f["last_close"]
    assert f["night_bars"] == 4 and f["gap_pts"] > 0
    # No spot bar of day d itself may leak into features.
    assert f["anchor_day"] < d
    v1 = shadow_forecast.forecast_from_features(f, "v1")
    assert v1 == daily_forecast.forecast_from_features(f)
    v2 = shadow_forecast.forecast_from_features(f, "v2")
    assert v2["model"] == shadow_forecast.MODEL_V2
    assert v2["range_pct"] > v1["range_pct"], (v1["range_pct"], v2["range_pct"])
    assert v2["anchor"] > v1["anchor"] > 0  # 22:30-anchored, gap absorbed
    print("PASS T+1 discipline + v1 arm identical + v2 interval wider than v1")
    conn.close()


def test_predict_settle_evaluate_backtest():
    conn = _fresh()
    days = _trading_days(25)
    _seed(conn, days)
    d = days[10].strftime("%Y%m%d")
    r = shadow_forecast.predict(conn, d)
    assert r["status"] == "ok" and set(r["v1"]) and set(r["v2"])
    rows = conn.execute("SELECT arm, model FROM daily_forecast_shadow WHERE d=?", (d,)).fetchall()
    assert len(rows) == 2
    s = shadow_forecast.settle(conn, d)
    assert s["status"] == "ok" and "v1" in s and "v2" in s
    ev = shadow_forecast.evaluate(conn)
    assert ev["arms"]["v1"]["samples"] == 1 and ev["arms"]["v2"]["samples"] == 1
    assert ev["arms"]["v1"]["enough"] is False
    bt = shadow_forecast.backtest(conn, 120)
    assert bt["replayed"] >= 20 and bt["arms"]["v1"]["samples"] >= 20
    assert bt["arms"]["v2"]["samples"] == bt["arms"]["v1"]["samples"]
    print("PASS predict/settle/evaluate/backtest (both arms replay >=20 days)")
    conn.close()


def test_production_tables_untouched():
    conn = _fresh()
    days = _trading_days(25)
    _seed(conn, days)
    shadow_forecast.backtest(conn, 120)
    assert conn.execute("SELECT COUNT(*) FROM daily_forecast_log").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM futu_night_snapshot").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM futu_intraday_snapshot").fetchone()[0] == 0
    print("PASS shadow never writes production forecast / night / intraday tables")
    conn.close()


def test_abx_pacing():
    import time as _t
    times = []
    t0 = _t.time()
    for _ in range(4):
        flow_snapshot.ticker_pace(times, window=0.3, max_calls=2)
    assert len(times) >= 2 and _t.time() - t0 >= 0.25
    print("PASS ticker_pace enforces the sliding window")
    # Static guard: subscribe() return value must be checked, diagnostics kept.
    s = open(os.path.join(ROOT, "hsi_dashboard/flow_snapshot.py"), encoding="utf-8").read()
    assert "if sret != RET_OK" in s and "sub_errors=" in s and "ticker_pace(pace)" in s
    print("PASS abx capture checks subscribe result + paces get_rt_ticker")


if __name__ == "__main__":
    test_night_attribution()
    test_t1_discipline_and_arm_equivalence()
    test_predict_settle_evaluate_backtest()
    test_production_tables_untouched()
    test_abx_pacing()
    print("ALL PASS")
