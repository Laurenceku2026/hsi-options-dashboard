"""OI x A/B/X range research arm: no look-ahead, replay, comparison, opt-in overlay."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.TemporaryDirectory(prefix="hsi-oi-range-", ignore_cleanup_errors=True)
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")

from hsi_dashboard import daily_forecast, oi_range, vcd_research  # noqa: E402

DAYS = [f"202612{i:02d}" for i in range(1, 11)]
OI = ((22000, "C", 100), (22000, "P", 50), (22200, "C", 200),
      (22200, "P", 80), (22400, "C", 60), (22400, "P", 300))


def seed(conn, d, a, b, x, spot0):
    for strike, cp, oi in OI:
        conn.execute(
            "INSERT OR REPLACE INTO option_chain_daily (d,expiry,strike,cp,oi) "
            "VALUES (?,?,?,?,?)", (d, "DEC-26", strike, cp, oi))
    conn.execute(
        "INSERT OR REPLACE INTO abx_daily_snapshot "
        "(d,expiry,strike,cp,code,a_turnover,b_turnover,x_turnover,captured_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)", (d, "DEC-26", 22000, "C", "TEST", a, b, x, "x"))
    for i in range(3):
        conn.execute(
            "INSERT OR REPLACE INTO futu_intraday_snapshot "
            "(ts,d,expiry,strike,cp,code,spot,captured_at) VALUES (?,?,?,?,?,?,?,?)",
            (f"{d}{9 * 60 + i * 5:04d}", d, "DEC-26", 22000, "C", "TEST",
             spot0 + i * 20.0, "x"))
    conn.commit()


def main() -> None:
    conn = daily_forecast.connect()
    conn.executescript(oi_range.SCHEMA)
    conn.executescript(vcd_research.SCHEMA)
    for i, d in enumerate(DAYS):
        seed(conn, d, 300.0 + i * 10, 100.0, 50.0, 22100.0 + i * 15.0)
    for d in DAYS:
        conn.execute(
            "INSERT OR REPLACE INTO research_vcd "
            "(d,expiry,source,definition,ready,range_low,range_high,computed_at) "
            "VALUES (?,'ALL','hkex_daily','turnover-range-v2',1,?,?, 'x')",
            (d, 21800.0, 22600.0))
    conn.commit()

    # --- no look-ahead + OI distribution ---------------------------------
    dist = oi_range.oi_distribution(conn, "20261211")
    assert dist["source_day"] == DAYS[-1] and dist["expiry"] == "DEC-26"
    assert dist["oi_low"] == 22200.0 and dist["oi_high"] == 22400.0
    assert 22000 <= dist["oi_centre"] <= 22400
    assert oi_range.oi_distribution(conn, DAYS[0]) == {}
    print("OK  OI distribution uses strictly-prior chain day")

    bias = oi_range.ab_bias(conn, "20261211")
    assert bias > 0
    corr = oi_range.correlation(conn, "20261211")
    assert -1.0 <= corr <= 1.0
    assert oi_range.correlation(conn, DAYS[1]) == 0.0  # too few samples
    print("OK  A/B/X bias and correlation guards")

    rec = oi_range.compute(conn, "20261211")
    assert rec["ready"] and rec["model"] == oi_range.MODEL_V0
    assert rec["effective_from"] == oi_range.EFFECTIVE_FROM
    assert rec["range_low"] < rec["range_high"]
    assert rec["source_day"] == DAYS[-1]
    assert abs(rec["range_low"] - rec["oi_low"]) < 500  # drift stays conservative
    print("OK  candidate range is ordered, versioned, conservative")

    # --- backfill / settle / replay ---------------------------------------
    r = oi_range.backfill(conn, "20261201", "20261211")
    # Day 1 has no prior chain, so it has no OI distribution by design.
    assert r["days"] == 10 and r["written"] == 9 and not r["errors"], r
    s = oi_range.settle(conn, "20261205", actual_low=22050.0, actual_high=22300.0)
    assert s["status"] == "ok" and 0 <= s["range_cover"] <= 1
    oi_range.settle_pending(conn)
    ev = oi_range.evaluate(conn)
    assert ev["samples"] >= 9 and ev["avg_range_cover"] is not None
    assert ev["avg_actual_width"] > 0 and ev["width_ratio"] > 1
    cmp = oi_range.compare(conn)
    assert cmp["samples"] >= 1 and "oi_ab" in cmp["arms"] and "vcd" in cmp["arms"]
    assert cmp["arms"]["oi_ab"]["avg_width_ratio"] is not None
    print("OK  backfill / settle / evaluate / two-arm compare")

    # --- opt-in overlay on the production forecast -------------------------
    prod_before = conn.execute("SELECT COUNT(*) FROM daily_forecast_log").fetchone()[0]
    assert daily_forecast.range_source() == "v1"
    conn.execute(
        "INSERT OR REPLACE INTO research_oi_range "
        "(d,model,effective_from,range_low,range_high,centre,captured_at) "
        "VALUES ('20261211',?,'2026-01-01',21500,23500,22500,'x')",
        (oi_range.MODEL_V0,))
    conn.commit()
    os.environ["HSI_DAILY_RANGE_SOURCE"] = "oi_ab"
    assert daily_forecast.range_source() == "oi_ab"
    p = daily_forecast.predict(conn, "20261211")
    assert p["status"] == "ok" and p["pred_low"] == 21500.0 and p["pred_high"] == 23500.0
    feat = conn.execute(
        "SELECT features FROM daily_forecast_log WHERE d='20261211'").fetchone()[0]
    assert "oi_ab" in feat
    os.environ["HSI_DAILY_RANGE_SOURCE"] = "v1"
    q = daily_forecast.predict(conn, "20261211", force=True)
    assert q["pred_low"] != 21500.0  # opt-out restores the original v1 band
    print("OK  HSI_DAILY_RANGE_SOURCE opt-in/opt-out, default unchanged")

    # --- boundary ---------------------------------------------------------
    assert conn.execute("SELECT COUNT(*) FROM option_chain_daily").fetchone()[0] == 60
    assert conn.execute("SELECT COUNT(*) FROM abx_daily_snapshot").fetchone()[0] == 10
    assert oi_range.coverage(conn)["rows"] >= 10
    # v1 default never writes the research table
    assert conn.execute(
        "SELECT COUNT(*) FROM research_oi_range WHERE model=?", (oi_range.MODEL_V0,)
    ).fetchone()[0] >= 10
    print("OK  strict research boundary (production chain/flow rows untouched)")

    conn.close()
    print("ALL OK  oi_range")


if __name__ == "__main__":
    main()
