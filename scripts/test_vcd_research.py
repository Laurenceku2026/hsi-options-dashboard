"""VCD research field: pure formula, max-pain baseline and research-table boundary."""
from __future__ import annotations

import math
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.TemporaryDirectory(prefix="hsi-vcd-research-", ignore_cleanup_errors=True)
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")

from hsi_dashboard import vcd_research  # noqa: E402


def _row(strike, cp, price, volume, oi):
    return {"strike": strike, "cp": cp, "price": price,
            "volume": volume, "oi": oi}


def _board(call_mult=1.0, put_mult=1.0):
    """Three strikes, 200-point steps; put side dominates by construction."""
    raw = [
        (22000, "C", 100, 10, 100), (22000, "P", 20, 5, 50),
        (22200, "C", 30, 20, 200), (22200, "P", 80, 10, 80),
        (22400, "C", 10, 5, 60), (22400, "P", 150, 20, 300),
    ]
    out = []
    for k, cp, price, vol, oi in raw:
        m = call_mult if cp == "C" else put_mult
        out.append(_row(k, cp, price, vol * m, oi))
    return out


def _seed(conn, d="20261215", expiry="DEC-26"):
    for r in _board():
        conn.execute(
            "INSERT OR REPLACE INTO option_chain_daily "
            "(d,expiry,strike,cp,oqp_close,volume,oi) VALUES (?,?,?,?,?,?,?)",
            (d, expiry, int(r["strike"]), r["cp"], r["price"], r["volume"], r["oi"]),
        )
    conn.commit()


def main() -> None:
    # --- pure formula -----------------------------------------------------
    m = vcd_research.compute(_board())
    call_total, put_total = 82_500.0, 195_000.0
    vcd = (22000 * 45_000 + 22200 * 10_000 + 22400 * 147_500) / 202_500
    assert m["ready"] is True
    assert m["definition"] == vcd_research.DEFINITION == "turnover-range-v2"
    # Confirmed VCD output is a turnover-weighted RANGE, not a single pivot.
    assert m["range_low"] == 22000.0 and m["range_high"] == 22400.0
    assert m["range_low"] < m["range_high"]
    assert m["total_call_turnover"] == call_total
    assert m["total_put_turnover"] == put_total
    assert m["net_turnover"] == call_total - put_total
    assert math.isclose(m["vcd_bias"], -112_500 / 277_500, rel_tol=1e-9)
    assert math.isclose(m["vcd_level"], vcd, rel_tol=1e-9)
    assert 22000 <= m["vcd_level"] <= 22400
    assert math.isclose(m["call_center"], 1_822_000_000 / 82_500, rel_tol=1e-9)
    assert math.isclose(m["put_center"], 4_358_000_000 / 195_000, rel_tol=1e-9)
    assert math.isclose(m["vcd_top3_share"], 1.0)
    assert 0 < m["vcd_width"] < 200
    assert m["contracts"] == 6 and m["strikes"] == 3
    print("OK  turnover-weighted pivot / side centres / bias / width")

    # classic OI max pain baseline: tie at 22200 and 22400 -> lowest strike
    assert m["max_pain"] == 22200.0
    assert math.isclose(m["vcd_vs_max_pain"], vcd - 22200.0, rel_tol=1e-9)
    print("OK  max-pain baseline and VCD-vs-max-pain gap")

    # signed bias flips when call turnover dominates
    bull = vcd_research.compute(_board(call_mult=6.0, put_mult=0.2))
    assert bull["vcd_bias"] > 0 and m["vcd_bias"] < 0
    assert bull["vcd_level"] < m["vcd_level"]
    print("OK  bias sign tracks Call/Put turnover shift")

    # no turnover -> no pivot, but OI baseline is still available
    empty = vcd_research.compute([])
    assert empty["ready"] is False and empty["vcd_level"] is None
    oi_only = vcd_research.compute([
        _row(22000, "C", 10, 0, 100), _row(22400, "P", 10, 0, 100),
    ])
    assert oi_only["ready"] is False and oi_only["max_pain"] == 22000.0
    assert oi_only["range_low"] is None and oi_only["vcd_vs_max_pain"] is None
    balanced = vcd_research.compute([
        _row(22000, "C", 10, 10, 0), _row(22000, "P", 10, 10, 0),
        _row(22400, "C", 10, 10, 0), _row(22400, "P", 10, 10, 0),
    ])
    assert balanced["ready"] is True and balanced["vcd_level"] is None
    assert balanced["range_low"] == 22000.0 and balanced["range_high"] == 22400.0
    bad = vcd_research.compute([
        _row(22000, "X", 10, 5, 1), _row(0, "C", 10, 5, 1),
        _row(float("nan"), "P", 10, 5, 1),
    ])
    assert bad["contracts"] == 0 and bad["ready"] is False
    print("OK  empty / OI-only / invalid rows")

    # --- research table boundary -----------------------------------------
    conn = vcd_research.connect()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS futu_chain_snapshot (
        d TEXT NOT NULL, expiry TEXT NOT NULL, strike INTEGER NOT NULL,
        cp TEXT NOT NULL, code TEXT NOT NULL, bid REAL, ask REAL, last REAL,
        iv REAL, volume INTEGER, oi INTEGER, delta REAL, gamma REAL,
        vega REAL, theta REAL, captured_at TEXT NOT NULL,
        PRIMARY KEY (d, expiry, strike, cp)
    ) WITHOUT ROWID;
    """)
    _seed(conn)
    _seed(conn, d="20261216", expiry="JAN-27")
    conn.execute(
        "INSERT OR REPLACE INTO futu_chain_snapshot "
        "(d,expiry,strike,cp,code,bid,ask,last,volume,oi,captured_at) "
        "VALUES ('20261215','DEC-26',22200,'C','HK.C',29,31,30,20,200,'x')"
    )
    conn.commit()
    tables_before = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    chain_rows_before = conn.execute("SELECT COUNT(*) FROM option_chain_daily").fetchone()[0]

    res = vcd_research.backfill(conn, "20261201", "20261231", source="hkex_daily")
    assert res["days"] == 2 and res["written"] == 2 and res["ready"] == 2, res
    assert res["errors"] == []
    assert set(vcd_research.available_days(conn, "hkex_daily", "20261201", "20261231")) == {
        "20261215", "20261216"}
    print("OK  backfill over available days")

    rec = vcd_research.compute_day(conn, "20261215", "DEC-26", "hkex_daily")
    assert math.isclose(rec["vcd_level"], vcd, rel_tol=1e-9)
    assert rec["range_low"] == 22000.0 and rec["range_high"] == 22400.0
    assert rec["expiry"] == "DEC-26" and rec["source"] == "hkex_daily"
    all_rec = vcd_research.compute_day(conn, "20261215", None, "hkex_daily")
    assert all_rec["expiry"] == vcd_research.ALL_EXPIRY
    assert all_rec["total_turnover"] == rec["total_turnover"]  # one expiry seeded
    print("OK  compute_day from option_chain_daily / expiry filter")

    futu = vcd_research.compute_day(conn, "20261215", "DEC-26", "futu_snapshot")
    assert futu["ready"] is True and futu["contracts"] == 1
    assert math.isclose(futu["total_call_turnover"], 30 * 20 * 50)
    print("OK  futu_chain_snapshot source adapter (mid/last price)")

    # idempotent save + by-expiry / explicit-expiry modes
    vcd_research.save(conn, rec)
    vcd_research.save(conn, rec)
    assert conn.execute(
        "SELECT COUNT(*) FROM research_vcd WHERE d='20261215' AND expiry='DEC-26'"
    ).fetchone()[0] == 1
    saved = conn.execute(
        "SELECT range_low,range_high,definition FROM research_vcd "
        "WHERE d='20261215' AND expiry='DEC-26'"
    ).fetchone()
    assert saved[0] == 22000.0 and saved[1] == 22400.0 and saved[2] == "turnover-range-v2"
    r2 = vcd_research.backfill(conn, "20261215", "20261215", by_expiry=True,
                               expiry="DEC-26")
    assert r2["written"] == 1
    print("OK  INSERT OR REPLACE / explicit expiry")

    tables_after = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    # connect() creates the research table up front; backfill must not add or
    # change any other table, and must not modify production rows.
    assert tables_after == tables_before and "research_vcd" in tables_before
    assert conn.execute("SELECT COUNT(*) FROM option_chain_daily").fetchone()[0] == chain_rows_before
    assert conn.execute("SELECT COUNT(*) FROM futu_chain_snapshot").fetchone()[0] == 1
    assert "research_vcd" in tables_after
    cov = vcd_research.coverage(conn)
    assert cov["rows"] >= 2 and cov["ready"] >= 2
    print("OK  strict research boundary (production tables untouched)")

    conn.close()
    print("ALL OK  vcd_research")


if __name__ == "__main__":
    main()
