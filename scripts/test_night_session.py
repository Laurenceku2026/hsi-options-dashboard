"""Verify the 22:30 night-HSI (GHSI) session capture and gap annotation.

Run from the project root:
    .venv/Scripts/python.exe scripts/test_night_session.py
"""

from __future__ import annotations

import os
import sqlite3
import sys
import types
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("USE_MOCK_DATA", "true")

try:
    import futu  # noqa: F401
except ImportError:
    stub = types.ModuleType("futu")
    stub.RET_OK = 0
    sys.modules["futu"] = stub

from hsi_dashboard import daily_view, flow_snapshot  # noqa: E402
import hsi_dashboard.i18n as i18n  # noqa: E402

HKT = ZoneInfo("Asia/Hong_Kong")


def _dt(day: str, hhmm: str) -> datetime:
    return datetime.strptime(day + hhmm, "%Y%m%d%H%M").replace(tzinfo=HKT)


def test_session_windows():
    # 2026-12-18 is a Friday; 19 Sat, 20 Sun, 21 Mon, 22 Tue.
    assert flow_snapshot.in_trading_session(_dt("20261218", "1000"))
    assert not flow_snapshot.in_night_session(_dt("20261218", "1000"))
    assert not flow_snapshot.in_trading_session(_dt("20261219", "1000"))
    # Evening 22:30 belongs to the NEXT trading day (Friday night -> Monday).
    assert flow_snapshot.in_night_session(_dt("20261218", "2230"))
    assert flow_snapshot.night_session_day(_dt("20261218", "2230")) == "20261221"
    # Small hours of Saturday belong to Friday's night session -> Monday.
    assert flow_snapshot.in_night_session(_dt("20261219", "0100"))
    assert flow_snapshot.night_session_day(_dt("20261219", "0100")) == "20261221"
    # Tuesday small hours belong to Monday night -> Tuesday itself.
    assert flow_snapshot.in_night_session(_dt("20261222", "0100"))
    assert flow_snapshot.night_session_day(_dt("20261222", "0100")) == "20261222"
    # Monday 01:00 (Sunday night) and Sunday 23:00 are NOT sessions.
    assert not flow_snapshot.in_night_session(_dt("20261221", "0100"))
    assert not flow_snapshot.in_night_session(_dt("20261220", "2300"))
    assert flow_snapshot.NIGHT_FUTURES_CODE == "HK.HSImain"
    print("OK  night session windows + trading-day attribution")


class _Snap:
    empty = False

    def itertuples(self):
        return [
            SimpleNamespace(code="HK.HSImain", last_price=22100.0),
            SimpleNamespace(code="HK.800000", last_price=22094.0),
        ]


class _Ctx:
    def get_market_snapshot(self, codes):
        return 0, _Snap()

    def close(self):
        pass


def _memory_db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(flow_snapshot.SCHEMA)
    return c


def test_capture_night():
    c = _memory_db()
    # Day session: no night bar written.
    r = flow_snapshot.capture_night(_dt("20261218", "1000"), conn=c)
    assert r["status"] == "off_session", r
    assert c.execute("SELECT COUNT(*) FROM futu_night_snapshot").fetchone()[0] == 0

    original = flow_snapshot.open_context
    flow_snapshot.open_context = lambda host="127.0.0.1", port=11111: _Ctx()
    try:
        r = flow_snapshot.capture_night(_dt("20261218", "2230"), conn=c)
        assert r["status"] == "ok", r
        assert r["d"] == "20261221" and r["last"] == 22100.0
        assert r["spot_ref"] == 22094.0
        row = c.execute("SELECT * FROM futu_night_snapshot").fetchone()
        assert row["ts"] == "202612182230" and row["d"] == "20261221"
        assert row["last"] == 22100.0
        # Same bar is idempotent (INSERT OR REPLACE).
        flow_snapshot.capture_night(_dt("20261218", "2230"), conn=c)
        assert c.execute("SELECT COUNT(*) FROM futu_night_snapshot").fetchone()[0] == 1
        # force outside session still writes (for a manual probe).
        r2 = flow_snapshot.capture_night(_dt("20261218", "1000"), force=True, conn=c)
        assert r2["status"] == "ok", r2
    finally:
        flow_snapshot.open_context = original
    cov = flow_snapshot.coverage(conn=c)
    assert "night_bars" in cov and cov["night_bars"] >= 1
    c.close()
    print("OK  capture_night writes futures-only bars, tagged to next trading day")


def test_overnight_gap():
    c = _memory_db()
    # Previous day closes at 21872.67; today's first 5-min spot bar gaps up.
    c.execute("INSERT INTO futu_intraday_snapshot (ts,d,expiry,strike,cp,code,spot,captured_at) "
              "VALUES ('202612171635','20261217','2612',22000,'C','C1',21872.67,'x')")
    c.execute("INSERT INTO futu_intraday_snapshot (ts,d,expiry,strike,cp,code,spot,captured_at) "
              "VALUES ('202612180925','20261218','2612',22000,'C','C1',22090.0,'x')")
    c.execute("INSERT INTO futu_night_snapshot (ts,d,last,spot_ref,captured_at) "
              "VALUES ('202612172230','20261218',21900.0,21872.67,'x')")
    c.execute("INSERT INTO futu_night_snapshot (ts,d,last,spot_ref,captured_at) "
              "VALUES ('202612180300','20261218',22100.0,21872.67,'x')")
    c.commit()
    g = daily_view.overnight_gap(c, "20261218")
    assert g["available"] is True
    assert abs(g["gap_pts"] - 217.33) < 0.01, g
    assert abs(g["gap_pct"] - 217.33 / 21872.67) < 1e-6
    assert g["night_bars"] == 2
    assert g["night_first"] == 21900.0 and g["night_last"] == 22100.0
    assert g["night_change_pts"] == 200.0
    # No night table data is mixed into the spot path.
    intra, day = daily_view._intraday_frame(c)
    assert day == "20261218" and len(intra) == 1 and float(intra["spot"].iloc[0]) == 22090.0
    c.close()
    print("OK  overnight_gap + night futures coverage, spot path untouched")


def test_i18n_notes():
    original = i18n.get_lang
    try:
        for lang in ("zh-Hant", "en"):
            i18n.get_lang = lambda l=lang: l
            note = i18n.t("path_gap_note", open="22,090.00", prev="21,872.67",
                          gap="+217", pct="+0.99%")
            assert "22:30" in note and "22,090.00" in note
            night = i18n.t("path_night_note", bars=2, first="21,900", last="22,100",
                           chg="+200", code="HK.HSImain")
            assert "HK.HSImain" in night and "22,100" in night
    finally:
        i18n.get_lang = original
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "scripts", "capture_flow_snapshot.py"), encoding="utf-8").read()
    assert '"night"' in src and "capture_night" in src
    assert "off_session" in src.split('if out["intraday"]')[1][:600]
    print("OK  bilingual gap/night notes + timer fallback to night capture")


def main() -> None:
    test_session_windows()
    test_capture_night()
    test_overnight_gap()
    test_i18n_notes()
    print("NIGHT SESSION TESTS PASSED")


if __name__ == "__main__":
    main()
