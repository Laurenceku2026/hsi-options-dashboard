"""Shared-market retention: 3-year cap, 6-month intraday untouched, user data safe."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_TMP = tempfile.TemporaryDirectory(prefix="hsi-retention-")
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")
os.environ["HSI_HKEX_ARCHIVE"] = str(Path(_TMP.name) / "archive")

from hsi_dashboard import data_retention, hkex_daily, paper_engine, sim_rules  # noqa: E402

NOW = datetime(2029, 1, 10, 17, 0, tzinfo=ZoneInfo("Asia/Hong_Kong"))
OLD = "20251002"          # older than 3 years before NOW
NEW = "20281215"          # inside the window


def _seed(c) -> None:
    from hsi_dashboard import flow_snapshot, futu_snapshot
    c.executescript(hkex_daily.SCHEMA + paper_engine.SCHEMA + sim_rules.SCHEMA
                    + flow_snapshot.SCHEMA + futu_snapshot.SCHEMA)
    for d in (OLD, NEW):
        c.execute("INSERT OR REPLACE INTO option_chain_daily (d,expiry,strike,cp) VALUES (?,'DEC-26',26000,'C')", (d,))
        c.execute("INSERT OR REPLACE INTO trading_calendar (d,is_trading) VALUES (?,1)", (d,))
        c.execute("INSERT OR REPLACE INTO ingest_log (d,rows,html_bytes,market_volume,market_oi,parsed_at) VALUES (?,1,1,1,1,'x')", (d,))
        c.execute("INSERT OR REPLACE INTO abx_daily_log (d,rows,ticks,status,captured_at) VALUES (?,1,1,'ok','x')", (d,))
    c.commit()
    sim_rules.save_ruleset("u@example.com", "keep-me", sim_rules.normalize_rules(None), conn=c)
    paper_engine.start("u@example.com", "keep-me", sim_rules.normalize_rules(None), conn=c)


def main() -> None:
    assert data_retention.cutoff_day(3, NOW).startswith("2026"), data_retention.cutoff_day(3, NOW)
    c = hkex_daily.connect()
    _seed(c)
    root = hkex_daily.archive_dir()
    (root / OLD[:6]).mkdir(parents=True, exist_ok=True)
    (root / NEW[:6]).mkdir(parents=True, exist_ok=True)
    old_file = root / OLD[:6] / f"hsio{OLD}.htm.gz"
    new_file = root / NEW[:6] / f"hsio{NEW}.htm.gz"
    old_file.write_bytes(b"x")
    new_file.write_bytes(b"x")

    # Preview is read-only.
    before = data_retention.preview(3, conn=c, now=NOW)
    assert before["rows"]["option_chain_daily"] == 1, before
    assert [p.name for p in before["archives"]] == [old_file.name], before["archives"]
    assert old_file.exists() and new_file.exists()

    out = data_retention.apply(3, conn=c, now=NOW)
    assert out["cutoff"] == before["cutoff"], out
    assert out["deleted"]["option_chain_daily"] == 1, out
    assert c.execute("SELECT COUNT(*) FROM option_chain_daily").fetchone()[0] == 1
    assert c.execute("SELECT d FROM option_chain_daily").fetchone()[0] == NEW
    for table in ("trading_calendar", "ingest_log", "abx_daily_log"):
        assert c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1, table
    assert not old_file.exists() and new_file.exists()
    assert [Path(p).name for p in out["archives_removed"]] == [old_file.name], out

    # Per-user data must never be pruned.
    assert c.execute("SELECT COUNT(*) FROM sim_rulesets").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM sim_paper_sessions").fetchone()[0] == 1
    assert paper_engine.active_session("u@example.com", conn=c)
    print("OK  3-year cap on shared daily rows + archives")

    # 5-minute intraday rows are handled separately by flow_snapshot.
    from hsi_dashboard import flow_snapshot
    c.executescript(flow_snapshot.SCHEMA)
    c.execute("INSERT OR REPLACE INTO futu_intraday_snapshot "
              "(ts,d,expiry,strike,cp,code,captured_at) VALUES (?,?,?,?,?,?,?)",
              ("202601010930", "20260101", "JAN-26", 26000, "C", "HK.JAN-2626000C", "x"))
    c.commit()
    data_retention.apply(3, conn=c, now=NOW)
    assert c.execute("SELECT COUNT(*) FROM futu_intraday_snapshot").fetchone()[0] == 1
    print("OK  intraday bars left to their own 6-month policy")

    assert data_retention.preview(3, conn=c, now=NOW)["rows"]["option_chain_daily"] == 0
    c.close()
    print("\nDATA RETENTION TESTS PASSED")


if __name__ == "__main__":
    main()
