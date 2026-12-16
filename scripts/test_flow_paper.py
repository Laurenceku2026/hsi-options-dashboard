"""5-minute snapshots + server-side paper engine on a temporary market DB."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.TemporaryDirectory(prefix="hsi-flow-paper-")
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")

from hsi_dashboard import flow_snapshot, paper_engine, sim_rules  # noqa: E402

OWNER = "paper@example.com"


def _insert_bar(c, ts: str, spot: float, vols: dict) -> None:
    now = datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")
    for (exp, strike, cp), vol in vols.items():
        mid = 100.0 + (strike - 26000) / 100.0
        code = f"HK.{exp}{strike}{cp}"
        c.execute(
            "INSERT OR REPLACE INTO futu_intraday_snapshot "
            "(ts,d,expiry,strike,cp,code,bid,ask,last,iv,volume,oi,"
            " delta,gamma,vega,theta,spot,captured_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, ts[:8], exp, strike, cp, code, mid - 1, mid + 1, mid, 20.0,
             vol, 500, 0.5, 0.01, 1.0, -1.0, spot, now),
        )
    c.execute(
        "INSERT OR REPLACE INTO futu_intraday_log (ts,rows,spot,status,note,captured_at) "
        "VALUES (?,?,?,'ok','',?)", (ts, len(vols), spot, now),
    )
    c.commit()


def _keys() -> dict:
    return {
        ("DEC-26", 26000, "C"): 100, ("DEC-26", 26000, "P"): 100,
        ("DEC-26", 26200, "C"): 100, ("DEC-26", 26200, "P"): 100,
        ("JAN-27", 26000, "C"): 50, ("JAN-27", 26000, "P"): 50,
    }


def main() -> None:
    c = flow_snapshot.connect()
    c.executescript(paper_engine.SCHEMA)
    # Seed a trading calendar so expiry_trading_day() can resolve DEC-26/JAN-27.
    for day in range(1, 31):
        c.execute("INSERT OR REPLACE INTO option_chain_daily (d,expiry,strike,cp) "
                  "VALUES (?,'DEC-26',26000,'C')", (f"202612{day:02d}",))
    for day in range(2, 30):
        c.execute("INSERT OR REPLACE INTO option_chain_daily (d,expiry,strike,cp) "
                  "VALUES (?,'JAN-27',26000,'C')", (f"202701{day:02d}",))
    c.commit()
    assert flow_snapshot.bar_ts(datetime(2026, 12, 16, 9, 47, 0)) == "202612160945"
    assert flow_snapshot.in_trading_session(datetime(2026, 12, 16, 10, 0, 0))
    assert not flow_snapshot.in_trading_session(datetime(2026, 12, 13, 10, 0, 0))  # Sunday
    assert not flow_snapshot.in_trading_session(datetime(2026, 12, 16, 3, 0, 0))
    print("OK  session windows / 5-minute buckets")

    rules = sim_rules.normalize_rules(None)
    rules["entry"]["signals"] = ["always"]
    rules["selection"]["min_oi"] = 0
    rules["selection"]["min_volume"] = 0
    rules["selection"]["min_premium"] = 1
    sid = paper_engine.start(OWNER, "live-test", rules, conn=c)
    assert paper_engine.active_session(OWNER, conn=c)["id"] == sid
    assert float(paper_engine.active_session(OWNER, conn=c)["equity"]) == rules["capital"]
    print("OK  start session with fresh capital")

    _insert_bar(c, "202612160945", 26050.0, _keys())
    assert flow_snapshot.latest_bar(c) == "202612160945"
    runs = paper_engine.tick_all(conn=c)
    assert runs and runs[0]["status"] == "ok", runs
    sess = paper_engine.active_session(OWNER, conn=c)
    assert sess["last_ts"] == "202612160945", sess
    assert runs[0].get("opened", 0) >= 1, "the 'always' signal should fill on the first bar"
    assert paper_engine.positions(sid, conn=c), "an order should have been filled"
    ev = paper_engine.events(sid, conn=c)
    assert any(e["kind"] == "open" for e in ev), ev
    print("OK  first bar opened a position:", runs[0])

    keys2 = {k: v + 30 for k, v in _keys().items()}
    _insert_bar(c, "202612160950", 26120.0, keys2)
    # A non-Pro owner must not be advanced by the background runner.
    assert paper_engine.tick_all(conn=c, allowed=set()) == []
    assert paper_engine.active_session(OWNER, conn=c)["last_ts"] == "202612160945"
    runs = paper_engine.tick_all(conn=c)
    assert runs and runs[0]["status"] == "ok", runs
    assert paper_engine.active_session(OWNER, conn=c)["last_ts"] == "202612160950"
    print("OK  second bar advanced the session:", runs[0])

    before = paper_engine.active_session(OWNER, conn=c)["equity"]
    runs = paper_engine.tick_all(conn=c)
    assert runs == [], "no new bar means no duplicate run"
    assert paper_engine.active_session(OWNER, conn=c)["equity"] == before
    print("OK  idempotent tick on the same bar")

    paper_engine.stop(OWNER, conn=c)
    assert paper_engine.active_session(OWNER, conn=c) is None
    sid2 = paper_engine.reset(OWNER, "live-test", rules, conn=c)
    assert sid2 != sid
    assert paper_engine.events(sid2, conn=c)[0]["kind"] == "start"
    assert float(paper_engine.active_session(OWNER, conn=c)["equity"]) == rules["capital"]
    print("OK  stop + reset")

    cov = flow_snapshot.coverage(c)
    assert cov["bars"] == 2 and cov["intraday_rows"] == 12, cov
    print("OK  coverage:", cov)
    c.close()
    print("\nFLOW / PAPER TESTS PASSED")


if __name__ == "__main__":
    main()
