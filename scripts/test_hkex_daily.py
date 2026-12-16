"""HKEX daily report parser / storage tests (offline fixture only)."""
from __future__ import annotations

import gzip
import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import hkex_daily as hd  # noqa: E402

DAY = "20261214"
FIXTURE = Path(ROOT) / "scripts" / "fixtures" / "hsio261214.htm.gz"


def _report():
    return hd.parse_report(gzip.open(FIXTURE, "rb").read().decode("latin-1"), DAY)


def test_parse_real_report() -> None:
    rep = _report()
    assert rep.trading_day == DAY, rep.trading_day
    assert rep.row_count == 2052, rep.row_count
    assert (rep.market_volume, rep.market_oi, rep.market_oi_change) == (8062, 118217, 1745)
    assert all(len(r) == len(hd.CHAIN_COLUMNS) for r in rep.rows)
    expiries = {r[1] for r in rep.rows}
    assert len(expiries) == 13, expiries
    assert rep.rows[1000][:4] == (DAY, "JUN-27", 25600, "P"), rep.rows[1000][:4]
    print("  PASS parse 2052 rows, 13 expiries, MARKET TOTAL reconciles")


def test_parse_legacy_dashes() -> None:
    """2025 reports use bare '-' placeholders; signed values must survive."""
    legacy = Path(ROOT) / "scripts" / "fixtures" / "hsio20251002.htm.gz"
    rep = hd.parse_report(gzip.open(legacy, "rb").read().decode("latin-1"), "20251002")
    assert rep.trading_day == "20251002"
    assert rep.row_count > 2000, rep.row_count
    assert all(len(r) == len(hd.CHAIN_COLUMNS) for r in rep.rows)
    assert all(isinstance(x, int) for r in rep.rows for x in r[4:])
    assert any(r[4 + 16] < 0 for r in rep.rows), "negative OI change lost"
    assert rep.market_volume == sum(r[4 + 14] for r in rep.rows)
    print(f"  PASS legacy dash placeholders ({rep.row_count} rows), signed values intact")


def test_reject_broken_report() -> None:
    text = gzip.open(FIXTURE, "rb").read().decode("latin-1")
    cases = [
        ("wrong header", "some other page"),
        ("truncated", text[: len(text) // 2]),
        ("bad total", text.replace("MARKET TOTAL              8062", "MARKET TOTAL              9999")),
        ("bad date", text.replace("14 DEC 2026, MONDAY", "02 JAN 2020, THURSDAY")),
    ]
    for label, broken in cases:
        try:
            hd.parse_report(broken, DAY)
        except hd.ReportParseError:
            continue
        raise AssertionError(f"{label} should have been rejected")
    print("  PASS structural changes are rejected, not silently ingested")


def test_storage_is_idempotent() -> None:
    tmp = tempfile.mkdtemp(prefix="hsi_market_test_")
    os.environ["HSI_MARKET_DB_PATH"] = os.path.join(tmp, "market.sqlite3")
    os.environ["HSI_HKEX_ARCHIVE"] = os.path.join(tmp, "archive")
    try:
        rep = _report()
        assert hd.store_report(rep) == 2052
        assert hd.store_report(rep) == 2052
        cov = hd.coverage()
        assert cov["days"] == 1 and cov["rows"] == 2052 and cov["first_day"] == DAY, cov
        conn = hd.connect()
        n = conn.execute("SELECT COUNT(*) n FROM ingest_log WHERE status='ok'").fetchone()["n"]
        assert n == 1, n
        assert conn.execute("SELECT is_trading FROM trading_calendar WHERE d=?", (DAY,)).fetchone()[0] == 1
        rows = list(hd.iter_chain(conn, DAY, DAY))
        assert len(rows) == 2052
        series = conn.execute(
            "SELECT * FROM option_chain_daily WHERE d=? AND expiry=? AND strike=? AND cp=?",
            (DAY, "JUN-27", 25600, "P"),
        ).fetchone()
        assert series["oqp_close"] == 3615 and series["oi"] == 51, dict(series)
        conn.close()
        p = hd.save_archive(DAY, gzip.open(FIXTURE, "rb").read())
        assert p.exists() and p.suffix == ".gz"
        hd.mark_non_trading("20261213")
        print("  PASS upsert is idempotent, coverage / streaming / archive work")
    finally:
        os.environ.pop("HSI_MARKET_DB_PATH", None)
        os.environ.pop("HSI_HKEX_ARCHIVE", None)


def main() -> None:
    test_parse_real_report()
    test_parse_legacy_dashes()
    test_reject_broken_report()
    test_storage_is_idempotent()
    print("HKEX DAILY TESTS PASSED")


if __name__ == "__main__":
    main()
