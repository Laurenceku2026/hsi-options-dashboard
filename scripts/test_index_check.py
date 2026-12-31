"""Tests for the read-only 'app forecast vs actual index' check."""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("USE_MOCK_DATA", "true")

from hsi_dashboard import index_check  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


def db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE daily_forecast_log (d TEXT PRIMARY KEY, model TEXT, "
              "anchor REAL, pred_high REAL, pred_low REAL, pred_close REAL, "
              "pred_dir TEXT, captured_at TEXT)")
    c.execute("CREATE TABLE futu_intraday_snapshot (ts TEXT, d TEXT, spot REAL)")
    c.execute("CREATE TABLE futu_night_snapshot (ts TEXT, d TEXT, last REAL)")
    return c


def seed(c):
    c.execute("INSERT INTO daily_forecast_log VALUES "
              "('20261223','v1-range-flow',22230.68,22309.88,22155.05,22232.46,'flat',"
              "'2026-12-23T09:16:34+08:00')")
    for ts, spot in (("202612230930", 22422.93), ("202612231000", 22700.0),
                     ("202612231045", 22814.07)):
        # two contract rows per bar, like the real table
        c.execute("INSERT INTO futu_intraday_snapshot VALUES (?,?,?)", (ts, "20261223", spot))
        c.execute("INSERT INTO futu_intraday_snapshot VALUES (?,?,?)", (ts, "20261223", spot))
    for ts, last in (("202612230250", 22378.0), ("202612230305", 22386.0)):
        c.execute("INSERT INTO futu_night_snapshot VALUES (?,?,?)", (ts, "20261223", last))


print("== state: today's real shape ==")
c = db()
seed(c)
s = index_check.state(c)
check(s["d"] == "20261223", "latest day from snapshot table")
check(s["has_forecast"] and s["has_spot"], "both arms present")
check(abs(s["pred_high"] - 22309.88) < 0.01 and abs(s["pred_low"] - 22155.05) < 0.01,
      "published band read verbatim")
check(abs(s["spot"] - 22814.07) < 0.01, "latest bar spot")
check(abs(s["actual_high"] - 22814.07) < 0.01 and abs(s["actual_low"] - 22422.93) < 0.01,
      "session high/low")
check(s["bars"] == 6 and s["last_ts"] == "202612231045", "snapshot count + freshness")
check(not s["in_band"] and abs(s["gap_to_band"] - 504.19) < 0.01, "breakout above band")
check(abs(s["vs_pred_close"] - 581.61) < 0.01, "delta vs predicted centre")
check(s["night_bars"] == 2 and s["night_first"] == 22378.0 and s["night_last"] == 22386.0,
      "night futures first/last")
check(s["model"] == "v1-range-flow" and s["pred_dir"] == "flat", "model + direction")

print("== state: inside band, explicit day, empty db ==")
c2 = db()
c2.execute("INSERT INTO daily_forecast_log VALUES "
           "('20261222','v1-range-flow',22214.8,22305.42,22128.26,22216.84,'flat','x')")
c2.execute("INSERT INTO futu_intraday_snapshot VALUES ('202612221635','20261222',22230.68)")
s2 = index_check.state(c2, "20261222")
check(s2["in_band"] and s2["gap_to_band"] == 0.0, "inside band has zero gap")
check(abs(s2["vs_pred_close"] - 13.84) < 0.01, "small delta")

c3 = db()
s3 = index_check.state(c3)
check(s3["d"] == "" and not s3["has_forecast"] and not s3["has_spot"], "empty db-safe")

c4 = db()
c4.execute("INSERT INTO daily_forecast_log VALUES "
           "('20261223','v1',1,2,0.5,1.2,'up','x')")
s4 = index_check.state(c4)
check(s4["d"] == "20261223" and s4["has_forecast"] and not s4["has_spot"],
      "falls back to forecast day when no snapshot")

print("== i18n ==")
zh, en = _MESSAGES["zh-Hant"], _MESSAGES["en"]
keys = [k for k in zh if k.startswith("ix_")]
check(len(keys) >= 15, "zh ix keys present")
check(all(k in en for k in keys), "every zh ix key has an en twin")

print(f"ALL INDEX CHECK TESTS PASSED ({ok})")
