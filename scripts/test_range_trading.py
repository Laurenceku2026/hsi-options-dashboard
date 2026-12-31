"""摸頂底區間交易：1C1P/1C2P、邊界反轉入場、點數止盈、月底低權利金門檻。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.TemporaryDirectory(prefix="hsi-range-trade-", ignore_cleanup_errors=True)
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")

from hsi_dashboard import flow_snapshot, paper_engine, sim_rules  # noqa: E402

DAY = "20261216"
EXP = "DEC-26"
KEYS = ((EXP, 22000, "C"), (EXP, 22000, "P"))


def seed_calendar(c):
    for day in range(1, 31):
        c.execute("INSERT OR REPLACE INTO option_chain_daily (d,expiry,strike,cp) "
                  "VALUES (?,'DEC-26',22000,'C')", (f"202612{day:02d}",))
    c.commit()


def bar(c, ts, spot, vol=100):
    for exp, strike, cp in KEYS:
        c.execute(
            "INSERT OR REPLACE INTO futu_intraday_snapshot "
            "(ts,d,expiry,strike,cp,code,bid,ask,last,iv,volume,oi,"
            " delta,gamma,vega,theta,spot,captured_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, ts[:8], exp, strike, cp, f"HK.{exp}{strike}{cp}",
             59.0, 61.0, 60.0, 20.0, vol, 500,
             0.5, 0.01, 1.0, -1.0, spot, "x"))
    c.execute("INSERT OR REPLACE INTO futu_intraday_log (ts,rows,spot,status,note,captured_at) "
              "VALUES (?,?,?,'ok','','x')", (ts, spot, len(KEYS)))
    c.commit()


def base_rules():
    r = sim_rules.normalize_rules(None)
    r["selection"]["min_oi"] = 0
    r["selection"]["min_volume"] = 0
    r["selection"]["min_premium"] = 1
    r["entry"]["signals"] = ["always"]
    r["range"]["enabled"] = True
    r["range"]["source"] = "fixed"
    r["range"]["fixed_low"] = 21900.0
    r["range"]["fixed_high"] = 22200.0
    r["range"]["max_capture_pct"] = 60.0
    r["range"]["min_reversal_points"] = 50.0
    return r


def play(c, owner, rules, spots, day=DAY):
    sid = paper_engine.start(owner, "range-test", rules, conn=c)
    out = []
    for i, spot in enumerate(spots):
        ts = f"{day}{9 * 60 + i * 5:04d}"
        bar(c, ts, spot, 100 + i)
        out.append((ts, paper_engine.tick_all(conn=c, allowed={owner})))
    ev = paper_engine.events(sid, conn=c)
    pos = paper_engine.positions(sid, open_only=False, conn=c)
    return sid, out, ev, pos


def main() -> None:
    c = paper_engine.connect()
    c.executescript(flow_snapshot.SCHEMA)
    seed_calendar(c)

    # 1C1P: 觸底反彈買上 -> 兩條腿 -> 到目標/反轉離場
    r = base_rules()
    r["order"]["structure"] = "1c1p"
    spots = [21900, 21910, 21980, 22050, 22100, 22200, 22120]
    sid, out, ev, pos = play(c, "edge1@example.com", r, spots)
    assert any(x["status"] == "ok" and x["opened"] for _, runs in out for x in runs), out
    legs = [p for p in pos if int(p["lots"]) > 0]
    assert len(legs) == 2 and {p["cp"] for p in legs} == {"C", "P"}, legs
    assert legs[0]["structure"] == "1c1p" and legs[0]["direction"] == "call"
    close_reasons = [e["detail"].split(" | ")[0] for e in ev if e["kind"] == "close"]
    assert any(x in ("range_target", "range_reversal") for x in close_reasons), close_reasons
    print("OK  1C1P 摸底反彈入場 + 點數目標／邊界反轉離場")

    # 1C2P: 長 1 call + 長 2 put
    r2 = base_rules()
    r2["order"]["structure"] = "1c2p"
    sid2, out2, ev2, pos2 = play(c, "edge2@example.com", r2, spots[:3], day="20261217")
    legs2 = [p for p in pos2 if int(p["lots"]) > 0]
    assert len(legs2) == 2
    qty = {p["cp"]: int(p["qty"]) for p in legs2}
    assert qty == {"C": 1, "P": 2}, qty
    print("OK  1C2P = 1 call + 2 put")

    # 月底/期業日門檻：非月底不開、月底開
    r3 = base_rules()
    r3["order"]["structure"] = "1c1p"
    r3["range"]["month_end_combo"] = True
    r3["session"]["entry_on_expiry_week"] = True
    r3["order"]["lots"] = 2
    _, out3, _, pos3 = play(c, "edge3@example.com", r3, spots[:3], day="20261218")
    assert not pos3, "month_end_combo must block a mid-month 1C1P"
    # 期業周（dte<=5）也算月底/期業日；避開到期日當天 dte=0 的既有過濾。
    _, out4, _, pos4 = play(c, "edge4@example.com", r3, spots[:3], day="20261225")
    assert pos4, "month_end_combo must allow a month-end 1C1P"
    assert all(int(p["lots"]) == 1 for p in pos4), "defensive lots scale halves 2 -> 1"
    print("OK  月底/期業日 + 注碼減半門檻")

    # 低權利金門檻
    r5 = base_rules()
    r5["order"]["structure"] = "1c1p"
    r5["range"]["max_combo_premium"] = 30.0  # mid = 60 points -> blocked
    _, _, _, pos5 = play(c, "edge5@example.com", r5, spots[:3], day="20261219")
    assert not pos5
    print("OK  低期權金上限攔截 1C1P")

    # 預設關閉：行為完全不變
    r6 = sim_rules.normalize_rules(None)
    r6["selection"]["min_oi"] = 0
    r6["selection"]["min_volume"] = 0
    r6["selection"]["min_premium"] = 1
    r6["entry"]["signals"] = ["always"]
    assert r6["range"]["enabled"] is False
    assert sim_rules.normalize_rules(None) == sim_rules.DEFAULT_RULES
    assert "摸頂底區間" in sim_rules.presets()
    print("OK  預設關閉 / 規則等價 / 預設集")

    c.close()
    print("ALL OK  range_trading")


if __name__ == "__main__":
    main()
