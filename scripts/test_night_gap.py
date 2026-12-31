"""Overnight night-futures data actually reaching the research arm (v2)."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
_DB = os.path.join(tempfile.mkdtemp(prefix="hsi-nightgap-"), "market.sqlite3")
os.environ["HSI_MARKET_DB_PATH"] = _DB

from hsi_dashboard import index_check, shadow_forecast  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


conn = shadow_forecast.connect()
conn.executescript("""
CREATE TABLE IF NOT EXISTS futu_night_snapshot (
    ts TEXT PRIMARY KEY, d TEXT NOT NULL, last REAL, spot_ref REAL,
    captured_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS futu_intraday_snapshot (ts TEXT, d TEXT, spot REAL);
CREATE TABLE IF NOT EXISTS abx_daily_snapshot (
    d TEXT, a_turnover REAL, b_turnover REAL, x_turnover REAL,
    tick_sample REAL);
""")

D = "20261223"
# T-1 day-session spot close 22,230.68 (2 research bars so spot_days works)
for ts, c in (("202612221600", 22230.68), ("202612221605", 22230.68)):
    conn.execute("INSERT INTO research_bar_5m "
                 "(ts,code,open,high,low,close,volume,turnover,filled_at) "
                 "VALUES (?,?,?,?,?,?,?,?,?)",
                 (ts, shadow_forecast.SPOT_CODE, c, c + 10, c - 10, c, 1, 1, "x"))
# The night-futures timer samples 22:30 -> 03:00; last 22,386 => +155 pts gap
for ts, last in (("202612222230", 22253.0), ("202612230250", 22378.0),
                 ("202612230305", 22386.0)):
    conn.execute("INSERT INTO futu_night_snapshot VALUES (?,?,?,?,?)",
                 (ts, D, last, 22230.68, "x"))

print("== snapshot fallback ==")
n = shadow_forecast.snapshot_night_for_day(conn, D)
check(n["bars"] == 3 and n["first"] == 22253.0 and n["last"] == 22386.0,
      "night snapshot aggregated")
check(n["hi"] == 22386.0 and n["lo"] == 22253.0 and n["change_pts"] == 133.0,
      "amplitude + change")
check(n["source"] == "night_snapshot", "source tagged")
check(shadow_forecast.snapshot_night_for_day(conn, "20261224")["bars"] == 0,
      "day without night data is empty")

nd = shadow_forecast.night_for_day(conn, D)
check(nd["bars"] == 3 and nd["source"] == "night_snapshot",
      "night_for_day falls back when research bars are missing")
check(shadow_forecast.night_for_day(conn, D, {})["source"] == "none",
      "backtest with explicit index ignores the snapshot fallback")

print("== features / v2 forecast ==")
f = shadow_forecast.build_features(conn, D)
check(f["night_source"] == "night_snapshot" and f["night_bars"] == 3,
      "features carry source + count")
check(abs(f["last_close"] - 22230.68) < 0.01 and abs(f["gap_pts"] - 155.32) < 0.01,
      "gap measured against T-1 close")
v1 = shadow_forecast.forecast_from_features(f, "v1")
v2 = shadow_forecast.forecast_from_features(f, "v2")
check(v2["anchor"] > v1["anchor"] + 100, "v2 anchor moves up with the gap")
check(v2["pred_high"] > v1["pred_high"] and v2["pred_low"] > v1["pred_low"],
      "v2 band shifts up")
check((v2["pred_high"] - v2["pred_low"]) > (v1["pred_high"] - v1["pred_low"]),
      "v2 band is wider (gap + night amplitude absorbed)")
check(v2["model"] == shadow_forecast.MODEL_V2, "model tagged")

print("== predict + index_check reads the shadow arm ==")
r = shadow_forecast.predict(conn, D)
check(r["status"] == "ok" and r["v2"]["pred_high"] == v2["pred_high"],
      "shadow predict uses the overnight-aware arm")
row = conn.execute("SELECT features FROM daily_forecast_shadow WHERE d=? AND arm='v2'",
                   (D,)).fetchone()
check("night_snapshot" in row[0], "features persisted with source")

conn.executescript("""
CREATE TABLE IF NOT EXISTS daily_forecast_log (
  d TEXT PRIMARY KEY, model TEXT, anchor REAL, pred_high REAL, pred_low REAL,
  pred_close REAL, pred_dir TEXT, captured_at TEXT);
""")
conn.execute("INSERT INTO daily_forecast_log VALUES (?,?,?,?,?,?,?,?)",
             (D, "v1-range-flow", 22230.68, v1["pred_high"], v1["pred_low"],
              v1["pred_close"], "flat", "2026-12-23T09:16:34+08:00"))
conn.execute("INSERT INTO futu_intraday_snapshot VALUES ('202612231100','20261223',22784.14)")
s = index_check.state(conn)
check(s["has_shadow"] and s["shadow_night_bars"] == 3, "card reads the shadow arm")
check(abs(s["shadow_gap_pts"] - 155.32) < 0.01, "card shows the overnight gap")
check(s["shadow_night_source"] == "night_snapshot", "card shows the source")
check(not s["shadow_in_band"] and not s["in_band"], "both bands broken by the real spot")

print(f"ALL OVERNIGHT GAP TESTS PASSED ({ok})")
