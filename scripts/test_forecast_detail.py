"""Merged forecast view: accuracy note, settlement detail, one path chart."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault("USE_MOCK_DATA", "true")

import pandas as pd  # noqa: E402
from hsi_dashboard import daily_view  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


fc = pd.DataFrame({
    "d": ["20261217", "20261218", "20261219", "20261220", "20261221", "20261222", "20261223"],
    "pred_dir": ["up", "up", "up", "flat", "flat", "flat", "flat"],
    "pred_low": [21914.211267, 21830.234508, 21932.751414, 21931.770168,
                 21931.770168, 22128.257556, 22155.047951],
    "pred_high": [22005.618376, 21921.291339, 22088.665893, 22085.039372,
                  22085.039372, 22305.422259, 22309.877522],
    "pred_close": [21959.914822, 21875.762924, 22010.708654, 22008.404770,
                   22008.404770, 22216.839907, 22232.462737],
    "actual_close": [21872.67, 22006.64, None, None, 22214.8, 22230.68, None],
    "dir_hit": [0, 1, None, None, 0, 1, None],
    "range_cover": [0.071268, 0.0, None, None, 0.241299, 0.842490, None],
    "close_err": [-0.003971, 0.005988, None, None, 0.009378, 0.000622, None],
    "settled_at": ["x", "x", None, None, "x", "x", None],
})

print("== settlement detail ==")
d = daily_view._settlement_frame(fc)
check(len(d) == 7, "every published forecast row kept, settled or not")
check(len(d.columns) == 10, "10 readable columns")
zh = _MESSAGES["zh-Hant"]
check(list(d.columns)[0] == zh["fc_col_d"] and zh["fc_col_actual_close"] in d.columns,
      "columns localised")
check(pd.isna(d.iloc[2][zh["fc_col_actual_close"]]), "unsettled actual stays empty")
check(d.iloc[5][zh["fc_col_pred_high"]] == 22305.4223, "numeric columns rounded")

print("== one chart, actual labels ==")
fig = daily_view.daily_path_chart(fc)
names = [tr.name for tr in fig.data]
check(zh["path_actual"] in names, "actual close trace present")
act = [tr for tr in fig.data if tr.name == zh["path_actual"]][0]
check(len(act.text) == 7 and "(22,231)" in [str(x) for x in act.text]
      and "" in [str(x) for x in act.text],
      "bracketed actual labels, empty where unsettled")
check(isinstance(daily_view.forecast_chart(fc), type(fig)), "old chart builder still importable")

print("== i18n ==")
en = _MESSAGES["en"]
keys = ("forecast_accuracy_note", "forecast_detail_title", "forecast_chart_merged",
        "path_actual_note") + tuple("fc_col_" + k for k in
        ("d", "pred_dir", "pred_low", "pred_high", "pred_close", "actual_close",
         "dir_hit", "range_cover", "close_err", "settled_at"))
check(all(k in zh and k in en for k in keys), "all new keys in both languages")
check("{n}" in zh["forecast_accuracy_note"] and "{n}" in en["forecast_accuracy_note"],
      "sample-count placeholder intact")

print(f"ALL FORECAST DETAIL TESTS PASSED ({ok})")
