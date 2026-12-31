"""Tests for the cross-month LC/SP/LP/SC totals companion view."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("USE_MOCK_DATA", "true")

import pandas as pd  # noqa: E402
from hsi_dashboard import strike_view  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402
from hsi_dashboard.turnover_flow import (  # noqa: E402
    FLOW_CN, FLOW_LC, FLOW_LP, FLOW_PN, FLOW_SC, FLOW_SP,
)

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


def chain(rows):
    return pd.DataFrame(rows, columns=[
        "code", "strike_price", "option_type", "turnover", "volume",
        "last_price", "open_interest", "prev_close_price",
    ])


BOARDS = [SimpleNamespace(strike_time="2026-12-30", label="near"),
          SimpleNamespace(strike_time="2027-01-28", label="next")]
# 2612: two strikes; 2701: one strike.  prev_close_price forces a price
# direction so the proxy A/B/X split is deterministic.
A = chain([
    ("A1", 18600.0, "CALL", 100.0, 10, 12.0, 30, 10.0),   # up -> A
    ("A2", 18600.0, "PUT", 80.0, 8, 9.0, 20, 10.0),       # down -> B
    ("A3", 18800.0, "CALL", 60.0, 6, 7.0, 15, 7.0),       # flat -> X
])
B = chain([
    ("B1", 18600.0, "CALL", 40.0, 4, 5.0, 12, 4.0),       # up -> A
])
PROCESSED = [A, B]
GRAND = 280.0

print("== monthly totals frame ==")
f = strike_view.monthly_totals(PROCESSED, BOARDS, metric="turnover",
                               group="strike", class_by="direction")
check(list(f["expiry"]) == ["2612", "2701", strike_view.TOTAL_ROW],
      "two month rows + TOTAL last")
check(abs(float(f.loc[f["expiry"] == strike_view.TOTAL_ROW, "total"].iloc[0])
          - GRAND) < 1e-6, "grand total equals sum of all turnover")
buckets = strike_view._totals_buckets(f)
check(set(buckets) == {FLOW_LC, FLOW_SP, FLOW_LP, FLOW_SC, FLOW_CN, FLOW_PN},
      "six direction buckets")
for b in buckets:
    check(abs(float(f[f["expiry"] != strike_view.TOTAL_ROW][b].sum())
              - float(f.loc[f["expiry"] == strike_view.TOTAL_ROW, b].iloc[0])) < 1e-6,
          f"month rows add up to TOTAL for {b}")

print("== same numbers as the distribution chart ==")
for group in ("strike", "contract"):
    d = strike_view.distribution(PROCESSED, BOARDS, metric="turnover",
                                 group=group, class_by="direction")
    t = strike_view.monthly_totals(PROCESSED, BOARDS, metric="turnover",
                                   group=group, class_by="direction")
    total = t[t["expiry"] == strike_view.TOTAL_ROW].iloc[0]
    for b in buckets:
        check(abs(float(d[b].sum()) - float(total[b])) < 1e-6,
              f"TOTAL {b} matches distribution sum ({group})")

print("== bullish / bearish / net convention ==")
row = f[f["expiry"] == strike_view.TOTAL_ROW].iloc[0]
neutral = 0.5 * (float(row[FLOW_CN]) + float(row[FLOW_PN]))
check(abs(float(row["bullish"])
          - (float(row[FLOW_LC]) + float(row[FLOW_SP]) + neutral)) < 1e-6,
      "bullish = LC + SP + half of neutral")
check(abs(float(row["bearish"])
          - (float(row[FLOW_LP]) + float(row[FLOW_SC]) + neutral)) < 1e-6,
      "bearish = LP + SC + half of neutral")
check(abs(float(row["net"])
          - ((float(row[FLOW_LC]) + float(row[FLOW_SP]))
             - (float(row[FLOW_LP]) + float(row[FLOW_SC])))) < 1e-6,
      "net = (LC+SP)-(LP+SC)")
check(abs(float(row["bullish"]) + float(row["bearish"]) - GRAND) < 1e-6,
      "bullish + bearish = grand total")

print("== chart ==")
fig = strike_view.totals_chart(f, metric="turnover", class_by="direction")
check(len(fig.data) == len(buckets) + 1, "one bar trace per bucket + net line")
xs = list(fig.data[0].x)
check(xs[-1] in (_MESSAGES["zh-Hant"]["strike_total_row"],
                 _MESSAGES["en"]["strike_total_row"]), "TOTAL is the last x label")
check(fig.layout.barmode == "relative", "diverging relative barmode")
labels = strike_view._labels("turnover", "direction")
neg_labels = {labels.get(b, b) for b in strike_view.NEGATIVE_FLOWS}
bars = [tr for tr in fig.data if tr.type == "bar"]
neg = [tr for tr in bars if tr.name in neg_labels]
check(len(neg) == 3, "three bearish / neutral-down bar traces")
check(all(float(max(tr.y)) <= 0 for tr in neg), "negative buckets stay below zero")
check(any(float(min(tr.y)) < 0 for tr in neg), "at least one negative value")
check(fig.data[-1].name in (_MESSAGES["zh-Hant"]["strike_net"],
                            _MESSAGES["en"]["strike_net"]), "net overlay name")

print("== non-flow fallback ==")
s = strike_view.monthly_totals(PROCESSED, BOARDS, metric="open_interest",
                               group="strike", class_by="direction")
check(set(strike_view._totals_buckets(s)) == {"CALL", "PUT"}, "call/put buckets only")
check(float(s.loc[s["expiry"] == strike_view.TOTAL_ROW, "net"].iloc[0]) == 0.0,
      "no bull/bear meaning for stock metrics")
check(abs(float(s.loc[s["expiry"] == strike_view.TOTAL_ROW, "total"].iloc[0])
          - 77.0) < 1e-6, "stock grand total")
tr = strike_view.monthly_totals(PROCESSED, BOARDS, metric="turnover",
                                group="contract", class_by="trade_type")
check(set(strike_view._totals_buckets(tr)) == set(strike_view.TRADE_BUCKETS),
      "trade-type buckets")

print("== csv + i18n ==")
csv = strike_view._totals_csv(f)
check("TOTAL" in csv and "bullish" in csv and "net" in csv, "csv carries total row + net")
keys = ("strike_totals_title", "strike_totals_chart_title", "strike_totals_axis",
        "strike_totals_month", "strike_total_row", "strike_grand_total",
        "strike_of_total", "strike_bullish_total", "strike_bearish_total",
        "strike_net", "strike_totals_empty", "strike_totals_csv",
        "strike_totals_caption", "strike_totals_nonflow_note")
for lang in ("zh-Hant", "en"):
    for k in keys:
        check(k in _MESSAGES[lang], f"i18n {lang}.{k}")
check(strike_view.monthly_totals([], [], metric="turnover").empty,
      "empty input -> empty frame")

print("PASS", ok, "checks")
