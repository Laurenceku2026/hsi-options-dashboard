"""Tests for the all-contract strike distribution view (friend's reference)."""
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

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


def chain(rows):
    return pd.DataFrame(rows, columns=[
        "code", "strike_price", "option_type", "turnover", "volume",
        "last_price", "open_interest",
    ])


BOARDS = [SimpleNamespace(strike_time="2026-12-30", label="near"),
          SimpleNamespace(strike_time="2027-01-28", label="next")]
# 2612: 18600 has both CALL and PUT -> Spread estimate; 18800 CALL only -> Block.
# 2701: 18600 CALL only -> Block.
A = chain([
    ("A1", 18600.0, "CALL", 100.0, 10, 12.0, 30),
    ("A2", 18600.0, "PUT", 80.0, 8, 9.0, 20),
    ("A3", 18800.0, "CALL", 60.0, 6, 7.0, 15),
])
B = chain([
    ("B1", 18600.0, "CALL", 40.0, 4, 5.0, 12),
])
PROCESSED = [A, B]
TOTAL_TURNOVER = 280.0
TOTAL_OI = 77.0

print("== month code ==")
check(strike_view.month_code("2026-12-30") == "2612", "YYMM prefix")
check(strike_view.month_code("2027-01-28") == "2701", "YYMM prefix 2")
check(strike_view.month_code("") == "", "empty prefix")

print("== direction buckets, merged by strike ==")
f = strike_view.distribution(PROCESSED, BOARDS, metric="turnover", group="strike",
                             class_by="direction")
buckets = [c for c in f.columns if c not in ("label", "strike", "expiry")]
check(len(buckets) == 6, "six A/B/X direction buckets")
check(abs(float(f[buckets].sum().sum()) - TOTAL_TURNOVER) < 1e-6,
      "flow split conserves turnover")
check(set(f["label"]) == {"18,600", "18,800"}, "200-point buckets")
check((f["expiry"] == "").all(), "merged group has no expiry column value")

print("== group by contract ==")
f2 = strike_view.distribution(PROCESSED, BOARDS, metric="turnover", group="contract",
                              class_by="direction")
check("2612-18,600" in set(f2["label"]) and "2701-18,600" in set(f2["label"]),
      "combined YYMM-strike axis")
check(len(f2) == 3, "three contract/strike buckets")
check(abs(float(f2[[c for c in f2.columns if c not in ('label', 'strike', 'expiry')]].sum().sum())
          - TOTAL_TURNOVER) < 1e-6, "group by contract conserves turnover")

print("== trade-type estimate (four reference legend buckets) ==")
f3 = strike_view.distribution(PROCESSED, BOARDS, metric="turnover", group="strike",
                              class_by="trade_type")
check(list(c for c in f3.columns if c not in ("label", "strike", "expiry"))
      == list(strike_view.TRADE_BUCKETS), "C/P Spread + C/P Block")
check(abs(float(f3[list(strike_view.TRADE_BUCKETS)].sum().sum()) - TOTAL_TURNOVER) < 1e-6,
      "trade-type split conserves turnover")
check(float(f3["C Spread"].sum()) > 0 and float(f3["P Spread"].sum()) > 0,
      "paired call/put -> spread estimate")
check(float(f3["C Block"].sum()) > 0, "one-sided call -> block")
f4 = strike_view.distribution(PROCESSED, BOARDS, metric="volume", group="contract",
                              class_by="trade_type")
check(float(f4[list(strike_view.TRADE_BUCKETS)].sum().sum()) == 28.0,
      "trade-type works on volume + contract group")

print("== stock metrics keep CALL/PUT only ==")
f5 = strike_view.distribution(PROCESSED, BOARDS, metric="open_interest", group="strike",
                              class_by="direction")
check([c for c in f5.columns if c not in ("label", "strike", "expiry")] == ["CALL", "PUT"],
      "no A/B/X split on open interest")
check(float(f5[["CALL", "PUT"]].sum().sum()) == TOTAL_OI, "open interest total")
f6 = strike_view.distribution(PROCESSED, BOARDS, metric="premium", group="strike",
                              class_by="direction")
check(abs(float(f6[["CALL", "PUT"]].sum().sum()) - (12 * 10 + 9 * 8 + 7 * 6 + 5 * 4)) < 1e-6,
      "premium = last x volume")

print("== chart / csv / i18n ==")
fig = strike_view.distribution_chart(f3, metric="turnover", class_by="trade_type",
                                     group="strike")
check(len(fig.data) == 4, "four stacked bar traces")
fig2 = strike_view.distribution_chart(f, metric="turnover", class_by="direction",
                                      group="strike")
check(len(fig2.data) == 6, "six diverging bar traces")
csv = strike_view._csv(f3)
check(csv.startswith("\ufefflabel,strike,expiry") and "C Spread" in csv, "csv export")
keys = ("strike_title", "strike_metric", "strike_group_contract",
        "strike_class_trade_type", "strike_c_spread", "strike_p_block",
        "strike_trade_note", "strike_stock_note", "strike_csv")
check(all(any(k in m for m in _MESSAGES.values()) for k in keys), "i18n keys present")
check(all(any(k in m for m in _MESSAGES.values())
          for k in ("obs_lift_title", "obs_lift_note")), "observation lift keys present")

print("ALL PASS", ok)
