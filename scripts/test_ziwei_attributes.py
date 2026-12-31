"""Tests for the structured Zi Wei attribute archive (friend's keyed-in table)."""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("USE_MOCK_DATA", "true")

import pandas as pd  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
from hsi_dashboard import daily_view, ziwei_attributes  # noqa: E402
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
    c.executescript(ziwei_attributes.SCHEMA)
    return c


print("== normalize / direction ==")
r = ziwei_attributes.normalize_row("2026-12-23", "午", "wealth", "紫微", "化祿",
                                   22800, "升", "流日目標", "hit 228")
check(r["d"] == "20261223" and r["target_point"] == 22800.0, "date + numeric target")
check(r["direction"] == "up" and r["palace"] == "wealth", "direction + palace")
for bad in (("bad-date",), ("20261223", "", "", "", "", 1, "", "", "")):
    pass
try:
    ziwei_attributes.normalize_row("bad-date")
    raise AssertionError("should reject")
except ValueError:
    check(True, "bad date rejected")
try:
    ziwei_attributes.normalize_row("20261223", attribute="")
    raise AssertionError("should reject")
except ValueError:
    check(True, "missing attribute name rejected")
try:
    ziwei_attributes.normalize_row("20261223", target_point="abc", attribute="x")
    raise AssertionError("should reject")
except ValueError:
    check(True, "non-numeric target rejected")
check(ziwei_attributes.normalize_direction("跌") == "down"
      and ziwei_attributes.normalize_direction("flat") == "flat"
      and ziwei_attributes.normalize_direction("???") == "", "direction map")

print("== CSV template / parse / import ==")
rows = ziwei_attributes.parse_csv(ziwei_attributes.template_csv())
check(len(rows) == 2, "template parses to 2 rows")
check(rows[0]["target_point"] == 22800.0 and rows[1]["target_point"] == 23000.0,
      "template point targets")
check(ziwei_attributes.parse_csv("d,attribute\n20261223,x\nbad,skipped\n").__len__() == 1,
      "malformed row skipped")
try:
    ziwei_attributes.parse_csv("d,foo\n20261223,x\n")
    raise AssertionError("should reject")
except ValueError:
    check(True, "missing columns rejected")

c = db()
check(ziwei_attributes.import_rows(rows, owner="friend", conn=c) == 2, "import 2 rows")
check(ziwei_attributes.count(c, owner="friend") == 2, "owner-scoped count")
# upsert on the same key, different target
upd = [dict(rows[0], target_point=22850.0)]
check(ziwei_attributes.import_rows(upd, owner="friend", conn=c) == 1, "upsert counts as 1")
lst = ziwei_attributes.list_rows(c, owner="friend")
check(len(lst) == 2 and [x for x in lst if x["d"] == "20261223"][0]["target_point"] == 22850.0,
      "upsert updated target")
check(ziwei_attributes.count(c) == 2 and ziwei_attributes.count(c, owner="other") == 0,
      "owner isolation")
txt = ziwei_attributes.export_csv(lst)
check(txt.startswith("\ufeffd,shichen") and len(ziwei_attributes.parse_csv(txt)) == 2,
      "export round-trips")
check(ziwei_attributes.delete_row(c, d="20261223", shichen="午",
                                  attribute="流日目標", owner="friend") == 1,
      "delete one row")
check(ziwei_attributes.count(c) == 1, "count after delete")
check(ziwei_attributes.add_attribute(d="20261224", shichen="辰", attribute="流日目標",
                                     target_point=22900, direction="up",
                                     owner="friend", conn=c) == 1, "in-app form path")

print("== target path ==")
path = ziwei_attributes.target_path(ziwei_attributes.list_rows(c, owner="friend"))
check(len(path) == 2 and path[0]["d"] == "20261224" and path[1]["d"] == "20261226",
      "one point per day, oldest first")
check(path[0]["target_point"] == 22900.0 and path[1]["target_point"] == 23000.0,
      "point values")
# two entries on the same day average
c2 = db()
c2.execute("INSERT INTO ziwei_attributes (d,shichen,attribute,target_point,created_at) "
           "VALUES ('20261223','午','a',22800,'x')")
c2.execute("INSERT INTO ziwei_attributes (d,shichen,attribute,target_point,created_at) "
           "VALUES ('20261223','未','b',22900,'x')")
p2 = ziwei_attributes.target_path(ziwei_attributes.list_rows(c2))
check(len(p2) == 1 and p2[0]["target_point"] == 22850.0 and p2[0]["n"] == 2,
      "same-day targets averaged")

print("== chart + i18n ==")
fc = pd.DataFrame({"d": ["20261223", "20261226"],
                   "pred_close": [22232.0, 22250.0],
                   "actual_close": [22814.0, None]})
fig = daily_view.attribute_path_chart(path, fc)
check(isinstance(fig, go.Figure) and len(fig.data) == 3, "target + forecast + actual traces")
check(fig.data[0].name == _MESSAGES["zh-Hant"]["attr_path_target"] or len(fig.data[0].x) == 2,
      "target trace has two points")
zh, en = _MESSAGES["zh-Hant"], _MESSAGES["en"]
keys = [k for k in zh if k.startswith("attr_")]
check(len(keys) >= 25, "zh attr keys present")
check(all(k in en for k in keys), "every zh attr key has an en twin")

print(f"ALL ZIWEI ATTRIBUTE TESTS PASSED ({ok})")
