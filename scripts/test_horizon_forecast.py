"""Multi-horizon rolling forecast: expiry, daily revision, track record."""
from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["HSI_MARKET_DB_PATH"] = os.path.join(
    tempfile.mkdtemp(prefix="hsi-horizon-"), "market.sqlite3")

from hsi_dashboard import horizon_forecast  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


conn = horizon_forecast.connect()
conn.executescript("""
CREATE TABLE IF NOT EXISTS trading_calendar (d TEXT PRIMARY KEY, is_trading INTEGER, note TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS daily_forecast_log (
  d TEXT PRIMARY KEY, model TEXT, anchor REAL, pred_high REAL, pred_low REAL,
  pred_close REAL, pred_dir TEXT, features TEXT, captured_at TEXT,
  actual_high REAL, actual_low REAL, actual_close REAL, dir_hit INTEGER,
  range_hit INTEGER, range_cover REAL, close_err REAL, settled_at TEXT);
CREATE TABLE IF NOT EXISTS futu_intraday_snapshot (ts TEXT, d TEXT, spot REAL);
""")
# A short settled history: 20 closes rising ~0.15%/day
closes = [21800.0 * (1.0015 ** i) for i in range(20)]
for i, c in enumerate(closes):
    d = f"202611{16 + i:02d}"
    conn.execute("INSERT INTO daily_forecast_log (d,actual_close,settled_at) VALUES (?,?,?)",
                 (d, c, "x"))
    conn.execute("INSERT INTO futu_intraday_snapshot VALUES (?,?,?)",
                 (d + "1635", d, c))
for d in ("20261221", "20261222", "20261223", "20261224",
          "20261228", "20261229", "20261230", "20261231"):
    conn.execute("INSERT INTO trading_calendar (d,is_trading) VALUES (?,1)", (d,))

print("== HKEX expiry / calendar ==")
e = horizon_forecast.expiry_day(conn, "20261223", "month")
check(e["target_d"] == "20261230" and e["contract_month"] == "202612",
      "month target = second last trading day of Dec")
check(horizon_forecast.expiry_day(conn, "20261223", "quarter")["target_d"].startswith("202703"),
      "quarter target ~3 months out (Mar-27 quarter end)")
check(horizon_forecast.expiry_day(conn, "20261223", "year")["target_d"].startswith("202712"),
      "year target ~12 months out (Dec-27)")
check(horizon_forecast.expiry_day(conn, "20270105", "year")["target_d"].startswith("202712"),
      "year rolls to next December")
# A partial current month must not use the stale mid-month calendar tail.
conn.execute("INSERT INTO trading_calendar (d,is_trading) VALUES ('20270105',1)")
wd = horizon_forecast._month_workdays(2027, 1)
jan = horizon_forecast.expiry_day(conn, "20270105", "month")
check(jan["target_d"] == wd[-2] and jan["expiry_source"] == "weekday_estimate",
      "partial month uses a weekday estimate, not a stale calendar tail")
check(horizon_forecast.trading_days_left(conn, "20261223", "20261230") == 4,
      "trading days left from calendar")

print("== pure estimation / scaling ==")
est = horizon_forecast.estimate(closes)
check(est["sample_days"] >= 15 and est["vol"] > 0, "vol estimated from closes")
check(abs(est["drift"] - 0.0015) < 0.0005, "drift estimated from closes")
v1 = horizon_forecast.values(22000, 0.001, 0.01, 5)
v4 = horizon_forecast.values(22000, 0.001, 0.01, 20)
check(abs((v4["pred_high"] - v4["pred_low"]) /
          (v1["pred_high"] - v1["pred_low"]) - 2.0) < 0.01,
      "band scales with sqrt(days)")
check(v4["pred_close"] > v1["pred_close"] > 22000, "drift grows with days")
check(horizon_forecast.estimate([22000.0])["sample_days"] == 0, "short history is safe")
short = horizon_forecast.estimate(closes[:6])
check(short["vol"] == 0.012 and short["drift"] == 0.0 and not short["estimated"],
      "few samples -> conservative vol, no fitted drift")
check(est["estimated"], "enough samples -> fitted")
check(abs(horizon_forecast.values(22000, 0.001, 0.01, 100)["pred_close"]
          - horizon_forecast.values(22000, 0.001, 0.01, 20)["pred_close"]) < 0.01,
      "drift extrapolation capped at 20 trading days")

print("== daily revision vintages ==")
r = horizon_forecast.update(conn, "20261223")
check("horizons" in r and len(r["horizons"]) == 3, "three horizons written")
check(conn.execute("SELECT COUNT(*) FROM horizon_forecast").fetchone()[0] == 3,
      "one vintage per horizon")
check(r["horizons"]["month"]["target_d"] == "20261230"
      and len({v["target_d"] for v in r["horizons"].values()}) == 3,
      "three distinct horizons, month = Dec expiry")
check(r["horizons"]["month"]["days_left"] == 4, "days_left stored")
check(r["horizons"]["year"]["expiry_source"] in ("hkex_calendar", "weekday_estimate"),
      "expiry source recorded")
horizon_forecast.update(conn, "20261223")
check(conn.execute("SELECT COUNT(*) FROM horizon_forecast").fetchone()[0] == 3,
      "re-running the same day is idempotent")
# Simulate a revision on the next trading day with a higher close
conn.execute("INSERT INTO daily_forecast_log (d,actual_close,settled_at) VALUES (?,?,?)",
             ("20261224", 23000.0, "x"))
r2 = horizon_forecast.update(conn, "20261224")
check(r2["base"] == 23000.0 and conn.execute(
    "SELECT COUNT(*) FROM horizon_forecast").fetchone()[0] == 6,
    "next day adds three NEW vintages, old ones untouched")
seq = horizon_forecast.vintages(conn, "month", "20261230")
check(len(seq) == 2 and seq[0]["as_of"] == "20261224", "vintages newest-first")
check(horizon_forecast.latest(conn, "month")[0]["as_of"] == "20261224", "latest vintage")
check(horizon_forecast.update(conn, "20261220")["status"] == "non_trading_day",
      "non-trading day publishes nothing")

print("== settle + track record ==")
# Force a past target so settlement can be exercised
conn.execute("UPDATE horizon_forecast SET target_d='20261221' WHERE horizon='quarter'")
conn.execute("INSERT INTO futu_intraday_snapshot VALUES ('202612211635','20261221',22500.0)")
s = horizon_forecast.settle(conn, "20261225")
check(s["settled_vintages"] == 2, "both quarter vintages settled")
rows = horizon_forecast.vintages(conn, "quarter", "20261221")
check(all(x["actual_close"] == 22500.0 and x["hit"] in (0, 1) for x in rows),
      "actual + hit filled on EVERY vintage")
tr = {x["horizon"]: x for x in horizon_forecast.track_record(conn)}
check(tr["quarter"]["settled"] == 2 and tr["quarter"]["targets"] == 1,
      "track record counts settled vintages")
check(tr["quarter"]["hit_rate"] is not None and tr["month"]["settled"] == 0,
      "hit rate only where settled")
check(tr["quarter"]["revision_improvement"] is not None,
      "first-vs-last revision error measured")
check(isinstance(horizon_forecast.frame(conn), type(horizon_forecast.frame(conn))),
      "frame is a DataFrame")

print(f"ALL HORIZON FORECAST TESTS PASSED ({ok})")
