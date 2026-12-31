"""Presentation tests for the multi-horizon section."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault("USE_MOCK_DATA", "true")

import pandas as pd  # noqa: E402
from hsi_dashboard import horizon_forecast, horizon_view  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


zh, en = _MESSAGES["zh-Hant"], _MESSAGES["en"]
keys = [k for k in zh if k.startswith("hz_")]
check(len(keys) >= 30, "zh horizon keys present")
check(all(k in en for k in keys), "every zh horizon key has an en twin")

records = [
    {"horizon": "month", "vintages": 3, "targets": 1, "settled": 0,
     "hit_rate": None, "mae": None, "revision_improvement": None},
    {"horizon": "year", "vintages": 5, "targets": 2, "settled": 3,
     "hit_rate": 0.6667, "mae": 0.0123, "revision_improvement": 0.0045},
]
tf = horizon_view._track_frame(records)
check(len(tf) == 2 and len(tf.columns) == 7, "track frame shape")
check(list(tf[zh["hz_track_h"]]) == [zh["hz_month"], zh["hz_year"]], "horizon labels")
check(tf.iloc[0][zh["hz_track_hit"]] == "—" and tf.iloc[1][zh["hz_track_hit"]] == "67%",
      "empty metrics use a dash")

vint = [
    {"as_of": "20261223", "horizon": "month", "target_d": "20261230",
     "pred_low": 22100.1234, "pred_high": 22900.5678, "pred_close": 22500.0,
     "days_left": 4, "actual_close": None, "err_pct": None, "hit": None},
    {"as_of": "20261224", "horizon": "month", "target_d": "20261230",
     "pred_low": 22200.0, "pred_high": 23000.0, "pred_close": 22600.0,
     "days_left": 3, "actual_close": 22800.0, "err_pct": 0.0088, "hit": 1},
]
vf = horizon_view._vintage_frame(vint)
check(isinstance(vf, pd.DataFrame) and len(vf) == 2 and len(vf.columns) == 10,
      "vintage frame shape")
check(zh["hz_col_as_of"] in vf.columns and zh["hz_col_hit"] in vf.columns,
      "localised columns")
check(vf.iloc[0][zh["hz_col_pred_low"]] == 22100.1234, "numeric rounding")
check(horizon_view._vintage_frame([]).empty, "empty vintages safe")
check(list(horizon_forecast.HORIZONS) == ["month", "quarter", "year"],
      "horizon order")

print(f"ALL HORIZON VIEW TESTS PASSED ({ok})")
