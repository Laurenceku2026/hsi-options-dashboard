"""Intraday path chart: collapse contract rows to 5-min bars + readable axis.

Run: .venv/Scripts/python.exe scripts/test_daily_path_chart.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.TemporaryDirectory(prefix="hsi-path-")
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")
os.environ["HSI_DB_PATH"] = str(Path(_TMP.name) / "billing.sqlite3")
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"

import pandas as pd  # noqa: E402
from hsi_dashboard import daily_forecast, daily_view, i18n  # noqa: E402


def test_clock_labels():
    x = daily_view._clock_labels(["202612170925", "202612170930", "202612171635"])
    assert x == ["09:25", "09:30", "16:35"], x
    assert len(set(x)) == 3
    print("  PASS ts -> HH:MM, one label per 5-min bar")


def test_intraday_frame_collapses_contract_rows():
    conn = daily_forecast.connect()
    # 3 bars x 4 contracts = 12 rows; only 3 points should be plotted.
    bars = [("202612170925", 21842.30), ("202612170930", 21835.72),
            ("202612171635", 21872.67)]
    for ts, spot in bars:
        for k in range(4):
            conn.execute(
                "INSERT OR REPLACE INTO futu_intraday_snapshot "
                "(ts,d,expiry,strike,cp,code,spot,captured_at) VALUES (?,?,?,?,?,?,?,?)",
                (ts, "20261217", "2612", 20000 + k * 200, "CALL", f"C{k}", spot,
                 "2026-12-17T09:25:00"),
            )
    conn.commit()
    frame, day = daily_view._intraday_frame(conn)
    conn.close()
    assert day == "20261217" and len(frame) == 3, len(frame)
    assert daily_view._clock_labels(frame["ts"]) == ["09:25", "09:30", "16:35"]
    assert list(frame["spot"]) == [21842.30, 21835.72, 21872.67]
    print("  PASS 12 contract rows collapse to 3 bars")


def test_intraday_chart_axis_and_labels():
    frame = pd.DataFrame({
        "ts": [f"20261217{h:02d}{m:02d}" for h in (9, 10, 13, 16)
               for m in (0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55)],
        "spot": [21800 + i * 2 for i in range(48)],
    })
    fig = daily_view.intraday_path_chart(frame, "20261217")
    assert len(fig.data[0].x) == 48
    assert fig.layout.xaxis.type == "category"
    assert len(fig.layout.xaxis.tickvals) <= 12
    assert fig.layout.xaxis.title.text and fig.layout.yaxis.title.text
    assert max(len(v) for v in fig.data[0].text if v) > 0
    shown = [v for v in fig.data[0].text if v]
    assert 1 <= len(shown) <= 13, len(shown)
    print("  PASS category axis, sparse ticks, ≤12 bracket labels, axis titles")


def test_daily_path_chart():
    frame = pd.DataFrame({
        "d": ["20261215", "20261216", "20261217"],
        "pred_high": [22100, 22050, 22006], "pred_low": [21700, 21750, 21914],
        "pred_close": [21900, 21900, 21960], "actual_close": [21930, 21956, 21872],
        "anchor": [21900, 21930, 21956],
    })
    fig = daily_view.daily_path_chart(frame)
    assert len(fig.data) >= 4
    assert fig.layout.xaxis.type == "category"
    assert fig.layout.xaxis.title.text
    print("  PASS daily path chart uses the same professional axis")


def test_caption_wording():
    zh = i18n._MESSAGES["zh-Hant"]["path_caption"]
    en = i18n._MESSAGES["en"]["path_caption"]
    assert zh.startswith("括號數字為點位，灰虛線為前收基準；")
    assert zh.endswith("日內路徑取自 5 分鐘現貨快照")
    assert "取代手繪" not in zh and "AI 不負責產生數字" not in zh
    assert "Replaces the hand drawing" not in en and "the AI does not produce numbers" not in en
    assert "daily_forecast_log" in zh and "5-min spot snapshots" in en
    print("  PASS caption wording exactly as requested (zh + en)")


def test_freshness_caption():
    saved = i18n.get_lang
    try:
        for lang, needle in (("zh-Hant", "16:35"), ("en", "16:35")):
            i18n.get_lang = lambda l=lang: l
            text = i18n.t("path_freshness", bar="16:35")
            assert needle in text and "{" not in text and "}" not in text, (lang, text)
            assert "5" in text and "09:" in text, (lang, text)
    finally:
        i18n.get_lang = saved
    src = Path(ROOT, "hsi_dashboard", "daily_view.py").read_text(encoding="utf-8")
    assert 't("path_freshness", bar=last_bar)' in src
    print("  PASS freshness caption renders latest bar + 5-min cadence")


def main():
    test_clock_labels()
    test_intraday_frame_collapses_contract_rows()
    test_intraday_chart_axis_and_labels()
    test_daily_path_chart()
    test_caption_wording()
    test_freshness_caption()
    print("DAILY PATH CHART TESTS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            _TMP.cleanup()
        except OSError:
            pass
