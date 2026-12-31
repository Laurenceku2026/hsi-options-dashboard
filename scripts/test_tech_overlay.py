"""Tests for the friend-style intraday technical overlay (presentation only)."""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("USE_MOCK_DATA", "true")

import pandas as pd  # noqa: E402
from hsi_dashboard import tech_overlay  # noqa: E402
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
    c.execute("CREATE TABLE research_bar_5m (ts TEXT, code TEXT, open REAL, high REAL, "
              "low REAL, close REAL, volume REAL, turnover REAL, filled_at TEXT)")
    c.execute("CREATE TABLE daily_forecast_log (d TEXT PRIMARY KEY, anchor REAL, "
              "pred_high REAL, pred_low REAL, pred_dir TEXT, actual_high REAL, "
              "actual_low REAL, actual_close REAL, dir_hit INTEGER, range_hit INTEGER, "
              "settled_at TEXT)")
    return c


CODE = tech_overlay.FUTURES_CODE


def bar(c, ts, price, vol=100.0):
    c.execute("INSERT INTO research_bar_5m VALUES (?,?,?,?,?,?,?,?,?)",
              (ts, CODE, price - 3, price + 6, price - 6, price, vol, vol * 50, "x"))


c = db()
# Thu-evening night bars belong to Friday 2026-12-18.
bar(c, "202612172230", 22010, 120)
bar(c, "202612172235", 22025, 130)
bar(c, "202612180255", 22040, 90)          # Fri small hours -> Friday session
# Friday day session.
for i, hhmm in enumerate(("0930", "0935", "0940", "0945", "0950", "0955",
                          "1000", "1005", "1010", "1015", "1020", "1630")):
    bar(c, "20261218" + hhmm, 22050 + i * 12, 100 + i)
# Fri-evening night bar belongs to MONDAY 2026-12-21 (roll over weekend).
bar(c, "202612182230", 22100, 140)
bar(c, "202612210930", 22120, 150)
c.execute("INSERT INTO daily_forecast_log VALUES (?,?,?,?,?,?,?,?,?,?,?)",
          ("20261218", 22000.0, 22200.0, 21800.0, "UP", 22210.0, 21990.0,
           22180.0, 1, 1, "2026-12-18T16:40:00"))

print("== session days / night ownership ==")
days = tech_overlay.session_days(c, limit=20, min_bars=1)
check(days == ["20261221", "20261218"], "newest-first trading days from bars")
check(tech_overlay._session_of(tech_overlay._dt("202612171700"))
      == ("20261218", "night"), "17:00 T+1 evening belongs to next trading day")
check(tech_overlay._session_of(tech_overlay._dt("202612182230"))
      == ("20261221", "night"), "Friday evening rolls to Monday")
check(tech_overlay._session_of(tech_overlay._dt("202612181000"))
      == ("20261218", "day"), "day session belongs to the same trading day")
check(tech_overlay.session_days(c, limit=20, min_bars=60) == [],
      "default threshold only offers complete sessions")
fri = tech_overlay.session_bars(c, "20261218")
mon = tech_overlay.session_bars(c, "20261221")
check(len(fri) == 15, "Friday = 3 night + 12 day bars")
check(len(mon) == 2, "Monday = 1 Fri-evening night + 1 day bar")
check(list(fri["session"]) == ["night"] * 3 + ["day"] * 12, "night first then day")
check(list(fri["ts"]) == sorted(fri["ts"]), "bars in chronological order")
check("202612182230" in list(mon["ts"]), "Friday evening rolls to Monday")
check("202612182230" not in list(fri["ts"]), "Friday evening not double-counted")
check(list(fri["label"])[0] == "12/17 22:30", "x label starts at 22:30")
check(tech_overlay.session_bars(c, "20261218", include_night=False)["session"].eq("day").all(),
      "night bars can be excluded")
check(tech_overlay.session_bars(c, "20990101").empty, "unknown day -> empty frame")

print("== indicators ==")
mas = tech_overlay.moving_averages(fri)
check(list(mas) == [5, 10, 20, 60], "four MA windows")
check(all(len(v) == len(fri) for v in mas.values()), "MA length matches bars")
check(abs(mas[5][4] - fri["close"].iloc[:5].mean()) < 1e-9, "SMA5 = mean of first 5 closes")
check(mas[5][0] == fri["close"].iloc[0], "SMA min_periods=1 avoids NaN")

fib = tech_overlay.fibonacci_levels(fri)
hi, lo = float(fri["high"].max()), float(fri["low"].min())
check(len(fib) == 7, "7 Fibonacci ratios")
check(abs(fib[0]["price"] - hi) < 1e-9, "ratio 0 = session high")
check(abs(fib[-1]["price"] - lo) < 1e-9, "ratio 1 = session low (same as reference)")
check(abs([x for x in fib if x["ratio"] == 0.5][0]["price"] - (hi + lo) / 2) < 1e-9,
      "0.5 = midpoint")
check(abs([x for x in fib if x["ratio"] == 0.236][0]["price"]
          - (hi - 0.236 * (hi - lo))) < 1e-9, "0.236 near the high (reference orientation)")
check(tech_overlay.fibonacci_levels(pd.DataFrame()) == [], "empty -> no levels")

prof = tech_overlay.volume_profile(fri)
check(len(prof) == 24, "24 price bins")
check(abs(float(prof["volume"].sum()) - float(fri["volume"].sum())) < 1e-6,
      "volume profile preserves total volume")
check(prof["price"].is_monotonic_increasing, "bins sorted by price")
check(tech_overlay.volume_profile(pd.DataFrame()).empty, "empty -> empty profile")

print("== forecast band (read only) ==")
band = tech_overlay.forecast_band(c, "20261218")
check(band["available"] and band["pred_high"] == 22200.0 and band["pred_low"] == 21800.0,
      "reads published forecast range")
check(band["anchor"] == 22000.0 and band["pred_dir"] == "UP" and band["settled"],
      "anchor / direction / settled")
check(not tech_overlay.forecast_band(c, "20261221")["available"], "no row -> unavailable")

print("== chart ==")
fig = tech_overlay.overlay_chart(fri, d="20261218", mas=mas, fib=fib,
                                 profile=prof, band=band)
names = [tr.name for tr in fig.data]
check(len(fig.data) == 7, "candles + 4 MAs + volume bars + profile ladder")
check("5 分鐘 K 線" in names, "candlestick trace present")
check(any(getattr(tr, "orientation", "") == "h" for tr in fig.data), "right-hand horizontal profile")
rects = [s for s in fig.layout.shapes if s.type == "rect"]
check(any(s.y0 == 21800.0 and s.y1 == 22200.0 for s in rects), "forecast band hrect")
check(any(abs(getattr(s, "y0", -1) - 22200.0) < 1e-6 and s.type == "line"
          for s in fig.layout.shapes), "pred_high line")
check(any(abs(getattr(s, "x0", -1) - 2.5) < 1e-6 and s.type == "line"
          for s in fig.layout.shapes), "night/day divider")
check(len([a for a in fig.layout.annotations if "預測上軌" in str(a.text)
           or "基準" in str(a.text)]) >= 2, "coloured price tags + band annotations")
check(fig.layout.xaxis.tickmode == "array", "sparse time ticks")
check(fig.layout.xaxis.rangeslider.visible is False, "candlestick range slider hidden")
check(len(fig.data[0].x) == len(fri), "numeric x aligned with bars")

fig2 = tech_overlay.overlay_chart(fri, d="20261218", mas=mas, fib=fib,
                                  profile=prof, band=band,
                                  show_ma=False, show_fib=False, show_band=False)
check(len(fig2.data) == 3, "toggles remove MAs (candles + volume + profile)")
check(not any(s.type == "rect" and s.y0 == 21800.0 and s.y1 == 22200.0
              for s in fig2.layout.shapes), "band toggle removes hrect")
check(any(s.type == "rect" and getattr(s, "x1", None) == 2.5
          for s in fig2.layout.shapes), "night shading rect is independent of band")

print("== title spacing & coverage definition ==")
check(fig.layout.margin.t >= 90, "top margin leaves room between title and plot")
check(float(fig.layout.legend.y) > 1.02, "legend sits clear of the chart top")
ttl = fig.layout.title
check("20261218" in ttl.text, "title still names the session day")
check(ttl.yref == "container" and ttl.yanchor == "top" and float(ttl.y) >= 0.95,
      "title is pinned to the top of the container, above the legend")
check(ttl.xref == "container" and ttl.xanchor == "left" and float(ttl.x) == 0.0,
      "title stays left aligned")
# 2026-12-21 real numbers: actual 21913-22265, forecast 21931.77-22085.04.
a_lo, a_hi, p_lo, p_hi = 21913.0, 22265.0, 21931.77016814193, 22085.039372378098
cov = tech_overlay.band_cover(a_lo, a_hi, p_lo, p_hi)
check(abs(cov - 0.43542387567092855) < 1e-9,
      "band_cover uses the realised range as denominator (same as settle)")
check(cov < 0.80, "12/21 coverage is below the hit threshold, matching the 'miss' flag")
check(tech_overlay.band_cover(a_lo, a_hi, a_lo, a_hi) == 1.0,
      "a band covering the whole session is 100%")
check(tech_overlay.band_cover(a_lo, a_hi, 23000, 23100) == 0.0,
      "a band entirely outside the session is 0%")
check("預測帶覆蓋率" in _MESSAGES["zh-Hant"]["ov_range_overlap"],
      "zh label names the settled-hit definition")
check("Band coverage" in _MESSAGES["en"]["ov_range_overlap"],
      "en label names the settled-hit definition")
check("80%" in _MESSAGES["zh-Hant"]["ov_caption"] and "80%" in _MESSAGES["en"]["ov_caption"],
      "caption states the 80% hit threshold")

print("== CSV ==")
csv = tech_overlay.overlay_csv(fri, mas, band)
check(csv.startswith("\ufeff"), "BOM for Excel")
head = csv.splitlines()[0]
for col in ("ts", "session", "close", "sma5", "sma60", "pred_high", "pred_low", "anchor"):
    check(col in head, "CSV column " + col)
check(len(csv.splitlines()) == len(fri) + 1, "one CSV row per bar")

print("== read-only boundary & i18n ==")
src = (ROOT / "hsi_dashboard" / "tech_overlay.py").read_text(encoding="utf-8")
for forbidden in ("INSERT ", "UPDATE ", "DELETE ", "CREATE TABLE", "futu_intraday_snapshot",
                  "futu_night_snapshot", "daily_forecast_shadow"):
    check(forbidden not in src, "no write / no production-table access: " + forbidden)
check("daily_forecast_log" in src, "reads the published v1 forecast log")
app = (ROOT / "app.py").read_text(encoding="utf-8")
check("tech_overlay.render_overlay_section()" in app, "section wired into app")
check("strike_view.render_all_contract_view" in app, "original distribution chart still wired")

keys = ["ov_title", "ov_day", "ov_empty", "ov_show_ma", "ov_show_fib", "ov_show_band",
        "ov_chart_title", "ov_candle", "ov_volume", "ov_profile", "ov_axis_point",
        "ov_band_label", "ov_pred_high", "ov_pred_low", "ov_anchor", "ov_last",
        "ov_day_open", "ov_high_low", "ov_bars", "ov_night_bars", "ov_pred_range",
        "ov_range_overlap", "ov_hit_yes", "ov_hit_no", "ov_no_forecast", "ov_csv",
        "ov_caption", "ov_disclaimer"]
for lang in ("zh-Hant", "en"):
    msg = _MESSAGES[lang]
    missing = [k for k in keys if k not in msg]
    check(not missing, "i18n keys in " + lang + " " + str(missing))
check("全部合約分檔總覽" in _MESSAGES["zh-Hant"]["strike_totals_caption"],
      "caption names the chart above (zh)")
check("All-contract strike distribution" in _MESSAGES["en"]["strike_totals_caption"],
      "caption names the chart above (en)")

print(f"\nALL {ok} CHECKS PASSED")
