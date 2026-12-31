"""Tests for the daily-forecast / totals / 時辰 observation integration."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DB = Path(tempfile.gettempdir()) / "hsi_forecast_test.sqlite3"
if DB.exists():
    DB.unlink()
os.environ["HSI_MARKET_DB_PATH"] = str(DB)

import pandas as pd  # noqa: E402
from hsi_dashboard import daily_forecast, daily_view, flow_snapshot, ziwei_observations  # noqa: E402
from hsi_dashboard.data_fetcher import pick_board_expiries, pick_three_board_expiries  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


def seed_snapshot(conn, d, closes):
    for i, c in enumerate(closes):
        conn.execute(
            "INSERT OR REPLACE INTO futu_intraday_snapshot"
            " (ts,d,expiry,strike,cp,code,spot,captured_at) VALUES (?,?,?,?,?,?,?,?)",
            (f"{d}{9 * 60 + i * 5:04d}", d, "DEC-26", 22000, "C", "TEST", c, "2026-12-17T09:00:00"),
        )
    conn.commit()


def seed_abx(conn, d, a, b, x):
    conn.execute(
        "INSERT OR REPLACE INTO abx_daily_snapshot"
        " (d,expiry,strike,cp,code,a_turnover,b_turnover,x_turnover,captured_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (d, "DEC-26", 22000, "C", "TEST", a, b, x, "2026-12-17T16:50:00"),
    )
    conn.commit()


print("== pure forecast ==")
f = {"last_close": 22000.0, "realized_range_pct": 0.012, "bias": 0.4}
p = daily_forecast.forecast_from_features(f)
check(p["model"] == "v1-range-flow", "model version")
check(p["pred_dir"] == "up", "bullish bias -> up")
check(p["pred_low"] < p["pred_close"] < p["pred_high"], "band ordered")
check(abs(p["pred_close"] - 22000.0) < 100, "drift is small")
check(daily_forecast.forecast_from_features({}) == {}, "empty features")
check(daily_forecast.forecast_from_features({**f, "bias": -0.4})["pred_dir"] == "down", "bearish bias")

print("== sqlite predict / settle / evaluate ==")
conn = daily_forecast.connect()
conn.executescript(flow_snapshot.SCHEMA)
seed_snapshot(conn, "20261215", [21800.0, 21900.0, 22000.0])
seed_snapshot(conn, "20261216", [22000.0, 22100.0, 22200.0])
seed_abx(conn, "20261215", 300.0, 100.0, 50.0)
seed_abx(conn, "20261216", 400.0, 100.0, 50.0)
r = daily_forecast.predict(conn, "20261217")
check(r["status"] == "ok", "predict writes forecast")
check(r["pred_dir"] == "up", "uses prior flow bias")
feat = daily_forecast.build_features(conn, "20261217")
check(feat["anchor_day"] == "20261216", "no look-ahead: anchor is T-1")
check(feat["flow_day"] == "20261216", "no look-ahead: flow is T-1")
check(daily_forecast.evaluate(conn)["samples"] == 0, "unsettled not counted")
s = daily_forecast.settle(conn, "20261217", actual_high=22350.0,
                          actual_low=22150.0, actual_close=22300.0)
check(s["status"] == "ok" and s["dir_hit"] == 1, "settle marks direction hit")
check(0 <= s["range_cover"] <= 1, "range coverage bounded")
ev = daily_forecast.evaluate(conn)
check(ev["samples"] == 1 and ev["dir_hit_rate"] == 1.0, "evaluate reads settled row")
check(len(daily_forecast.frame(conn)) == 1, "frame for chart")
check(daily_forecast.pending_settlements(conn) == [], "no pending after settle")

print("== pre-open band is locked for the day ==")
r2 = daily_forecast.predict(conn, "20261217")
check(r2["status"] == "locked", "second predict does not rewrite the band")
check(r2["pred_high"] == r["pred_high"] and r2["pred_low"] == r["pred_low"]
      and r2["captured_at"] == r["captured_at"], "locked band is byte-identical")
# Revised T-1 flow must NOT move today's published range mid-session.
seed_abx(conn, "20261216", 100.0, 400.0, 50.0)
r3 = daily_forecast.predict(conn, "20261217")
check(r3["status"] == "locked" and r3["pred_dir"] == "up",
      "no intraday drift even when prior-day flow is revised")
forced = daily_forecast.predict(conn, "20261217", force=True)
check(forced["status"] == "ok" and forced["pred_dir"] == "down",
      "explicit --force recomputes from revised data")
settled = conn.execute(
    "SELECT settled_at, actual_close FROM daily_forecast_log WHERE d='20261217'"
).fetchone()
check(settled[0] is not None and settled[1] == 22300.0,
      "force never erases the settled outcome")
fig = daily_view.forecast_chart(daily_forecast.frame(conn))
check(len(fig.data) >= 3, "chart has band + lines")
conn.close()

print("== all-contract totals ==")
df = pd.DataFrame({"turnover": [100.0, 200.0], "volume": [3.0, 4.0],
                   "last_price": [10.0, 20.0], "open_interest": [5.0, 6.0],
                   "strike_price": [22000.0, 22200.0], "option_type": ["CALL", "PUT"],
                   "code": ["A", "B"]})
v = daily_view.totals([df, df], 0.5)
check(v["turnover"] == 600.0 and v["volume"] == 14.0, "sum across boards")
check(v["premium"] == 220.0, "premium = price x volume")
check(v["contracts"] == 4, "contract count")

print("== 時辰 observations ==")
rows = ziwei_observations.parse_csv(ziwei_observations.template_csv())
check(len(rows) == 2 and rows[0]["shichen"] == "午", "template parses")
check(ziwei_observations.outcome_value("up") == 1.0 and ziwei_observations.outcome_value("跌") == -1.0,
      "outcome mapping")
conn = ziwei_observations.connect()
n = ziwei_observations.import_rows(rows, owner="friend", conn=conn)
check(n == 2 and ziwei_observations.count(conn) == 2, "import rows")
check(ziwei_observations.daily_features(conn)[0]["momentum"] == 0.27, "daily momentum score")
conn.close()

print("== in-app 時辰 recording (時辰 -> 實際結果) ==")
conn = ziwei_observations.connect()
ziwei_observations.add_observation(d="2026-12-18", shichen="午", outcome="up",
                                  metric="mom_up", value=0.7, note="測試",
                                  owner="friend", conn=conn)
check(ziwei_observations.count(conn, owner="friend") == 3, "form writes one record")
lst = ziwei_observations.list_rows(conn, owner="friend")
check(len(lst) == 3 and lst[0]["d"] == "20261218", "list_rows filtered by owner")
txt = ziwei_observations.export_csv(lst)
check(txt.startswith("\ufeffd,shichen") and len(ziwei_observations.parse_csv(txt)) == 3,
      "export csv round-trips")
check(ziwei_observations.delete_row(conn, d="20261218", shichen="午",
                                    metric="mom_up", owner="friend") == 1,
      "delete one record")
check(ziwei_observations.count(conn, owner="friend") == 2, "count after delete")
try:
    ziwei_observations.normalize_row("bad-date", "午", "up", "mom_up", 1.0)
    check(False, "invalid date rejected")
except ValueError:
    check(True, "invalid date rejected")
try:
    ziwei_observations.normalize_row("20261217", "午", "maybe", "mom_up", 1.0)
    check(False, "invalid outcome rejected")
except ValueError:
    check(True, "invalid outcome rejected")

print("== auto-generated point path (replaces hand drawing) ==")
check(daily_view._bracket_labels(pd.Series([22000.0, 22100.0])) == ["(22,000)", "(22,100)"],
      "bracketed point labels")
check(len(daily_view.daily_path_chart(daily_forecast.frame(conn)).data) >= 3,
      "daily path chart has band + lines")
intra, day = daily_view._intraday_frame(conn)
check(not intra.empty and day == "20261216", "intraday path uses 5-min snapshot")

conn.close()

print("== four boards / i18n ==")
exp = pd.DataFrame({"strike_time": ["2026-12-30", "2027-01-28", "2027-02-25", "2027-03-30", "2027-04-29"],
                    "expiration_cycle": ["MONTH"] * 5,
                    "option_expiry_date_distance": [5, 30, 60, 90, 120]})
b = pick_board_expiries(exp)
check(len(b) == 4 and [x.label for x in b] == ["near", "next", "quarter", "fourth"], "4 expiries 2612->2703")
check(len(pick_three_board_expiries(exp)) == 3, "old alias still 3")
keys = ("totals_title", "totals_net", "daily_trend_title", "forecast_title",
        "forecast_caption", "obs_title", "obs_template",
        "path_title", "path_caption", "obs_form_title", "obs_save", "obs_export")
check(all(any(k in m for m in _MESSAGES.values()) for k in keys), "i18n keys present")

try:
    DB.unlink(missing_ok=True)
except PermissionError:
    pass
print("ALL PASS", ok)


def pick_three_board_expiries(exp):
    from hsi_dashboard.data_fetcher import pick_three_board_expiries
    return pick_three_board_expiries(exp)
