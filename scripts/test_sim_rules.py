"""Ruleset schema / persistence and event-replay engine tests (offline, deterministic)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from hsi_dashboard import hkex_daily, sim_engine, sim_rules  # noqa: E402

DAYS = ["20260105", "20260106", "20260107", "20260108", "20260109",
        "20260112", "20260113", "20260114", "20260115", "20260116"]
STRIKES = [20000, 20200, 20400, 20600, 20800]
EXPIRY = "JAN-26"
SPOT = [20380, 20410, 20460, 20420, 20480, 20520, 20500, 20560, 20600, 20630]


def _synthetic_db(path: str):
    conn = hkex_daily.connect(Path(path))
    conn.executescript(sim_rules.SCHEMA)
    for i, d in enumerate(DAYS):
        spot = SPOT[i]
        for k in STRIKES:
            tv = max(5, 120 - abs(k - spot) // 10)
            for cp in ("C", "P"):
                intrinsic = max(0, spot - k) if cp == "C" else max(0, k - spot)
                qp = intrinsic + tv
                conn.execute(
                    "INSERT OR REPLACE INTO option_chain_daily "
                    "(d,expiry,strike,cp,ah_open,ah_high,ah_low,ah_close,ah_volume,"
                    "day_open,day_high,day_low,oqp_close,oqp_change,iv,day_volume,"
                    "c_high,c_low,volume,oi,oi_change) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (d, EXPIRY, k, cp, 0, 0, 0, 0, 0, qp, qp + 3, qp - 3, qp, 0, 20,
                     30, qp + 5, qp - 5, 30, 1000, 300),
                )
        conn.execute("INSERT OR REPLACE INTO trading_calendar (d,is_trading) VALUES (?,1)", (d,))
    conn.commit()
    return conn


def setup_module():
    global TMP, CONN
    TMP = tempfile.mkdtemp(prefix="hsi_sim_test_")
    os.environ["HSI_MARKET_DB_PATH"] = os.path.join(TMP, "market.sqlite3")
    os.environ["HSI_HKEX_ARCHIVE"] = os.path.join(TMP, "archive")
    CONN = _synthetic_db(os.environ["HSI_MARKET_DB_PATH"])


def teardown_module():
    CONN.close()
    os.environ.pop("HSI_MARKET_DB_PATH", None)
    os.environ.pop("HSI_HKEX_ARCHIVE", None)


def test_normalize_defaults_and_rejections() -> None:
    assert sim_rules.normalize_rules(None) == sim_rules.DEFAULT_RULES
    assert sim_rules.normalize_rules({"unknown_group": 1, "capital": 500000})["capital"] == 500000
    r = sim_rules.normalize_rules({"entry": {"signal_mode": "all", "signals": ["always"]}})
    assert r["entry"]["signal_mode"] == "all"
    assert r["order"]["structure"] == "long_call"
    bad = [
        {"capital": 1},
        {"order": {"structure": "iron_condor"}},
        {"cost": {"exchange_fee_per_side": 0}},
        {"entry": {"signals": []}},
        {"selection": {"expiries": ["far"]}},
        {"risk": {"max_positions": 999}},
    ]
    for raw in bad:
        try:
            sim_rules.normalize_rules(raw)
        except sim_rules.RulesetError:
            continue
        raise AssertionError(f"should have been rejected: {raw}")
    print("  PASS ruleset defaults, coercion and bounds")


def test_ruleset_persistence() -> None:
    owner = "member@example.com"
    rid = sim_rules.save_ruleset(owner, "test-1", {"capital": 250000}, CONN)
    assert rid > 0
    assert sim_rules.save_ruleset(owner, "test-1", {"capital": 300000}, CONN) == rid
    items = sim_rules.list_rulesets(owner, CONN)
    assert len(items) == 1 and items[0]["rules"]["capital"] == 300000, items
    assert sim_rules.get_ruleset(owner, "test-1", CONN)["name"] == "test-1"
    sim_rules.copy_ruleset(owner, "test-1", "test-2", CONN)
    assert len(sim_rules.list_rulesets(owner, CONN)) == 2
    assert not sim_rules.list_rulesets("other@example.com", CONN)
    sim_rules.delete_ruleset(owner, "test-2", CONN)
    assert len(sim_rules.list_rulesets(owner, CONN)) == 1
    try:
        sim_rules.save_ruleset("", "x", {}, CONN)
    except sim_rules.RulesetError:
        pass
    else:
        raise AssertionError("empty owner must be rejected")
    sim_rules.record_run(owner, "test-1", DAYS[0], DAYS[-1], {"ok": True}, CONN)
    print("  PASS ruleset CRUD, per-owner isolation, run log")


def test_hard_exchange_rules() -> None:
    assert sim_engine.CONTRACT_MULTIPLIER == 50
    assert sim_engine.EXCHANGE_FEE_PER_SIDE == 10.54
    assert sim_engine.MIN_TICK_POINTS == 1
    r = sim_rules.normalize_rules(None)
    assert sim_engine.fees(2, 1, r) == (20 + 10.54) * 2
    assert sim_engine.strike_step(22000) == 200
    assert sim_engine.strike_step(10000) == 100
    assert sim_engine.strike_step(4000) == 50
    print("  PASS multiplier / tick / exchange fee / strike intervals")


def test_parity_spot_and_expiry_calendar() -> None:
    chain = {(r["expiry"], int(r["strike"]), r["cp"]): dict(r) for r in hkex_daily.iter_chain(CONN, DAYS[0], DAYS[0])}
    est = sim_engine.implied_spot(chain, EXPIRY)
    assert abs(est - SPOT[0]) < 1.0, (est, SPOT[0])
    assert sim_engine.expiry_trading_day(EXPIRY, DAYS) == "20260115"
    assert sim_engine.ordered_expiries(chain, DAYS[0]) == [EXPIRY]
    print("  PASS put-call-parity spot estimate and HKEX expiry date")


def _base_rules(**over):
    r = sim_rules.normalize_rules(None)
    r["entry"]["signals"] = ["always"]
    r["entry"]["direction"] = "call"
    r["selection"]["min_oi"] = 0
    r["selection"]["min_volume"] = 0
    r["selection"]["exit_before_expiry_days"] = 3
    r["exit"]["max_hold_days"] = 30
    # Deterministic smoke test: the synthetic ATM premium is ~120pt = HK$6,000,
    # so relax the risk caps to let several positions fill on a small account.
    # Production defaults (capital 50,000 / max_premium_pct 20) allow one lot.
    r["risk"]["max_premium_pct"] = 100
    r["risk"]["max_margin_pct"] = 100
    r["risk"]["daily_loss_limit"] = 0
    return r


def test_engine_no_lookahead_and_european() -> None:
    res = sim_engine.run_backtest(_base_rules(), DAYS[0], DAYS[-1], CONN)
    assert len(res.equity_curve) == len(DAYS), len(res.equity_curve)
    assert res.trades, "synthetic chain should produce at least one trade"
    first_equity = res.equity_curve[0][1]
    assert first_equity == 50_000, "no trade may be filled on the first (signal) day"
    for t in res.trades:
        assert DAYS.index(t.opened_d) >= 1, t
        assert DAYS.index(t.closed_d) >= DAYS.index(t.opened_d), t
        assert t.reason not in ("early_exercise", "american_exercise"), t
    assert res.metrics["trades"] == len(res.trades)
    assert res.metrics["fees_total"] > 0
    assert all(isinstance(v, float) for _, v in res.equity_curve)
    print(f"  PASS {len(res.trades)} trades, T+1 fills only, European settlement")


def test_engine_cost_sensitivity() -> None:
    cheap = sim_engine.run_backtest(_base_rules(), DAYS[0], DAYS[-1], CONN)
    expensive = sim_rules.normalize_rules(_base_rules())
    expensive["cost"]["commission_per_side"] = 500
    expensive["cost"]["slippage_ticks"] = 10
    pricey = sim_engine.run_backtest(expensive, DAYS[0], DAYS[-1], CONN)
    assert pricey.metrics["fees_total"] > cheap.metrics["fees_total"]
    assert pricey.metrics["end_equity"] <= cheap.metrics["end_equity"], (
        cheap.metrics["end_equity"], pricey.metrics["end_equity"]
    )
    print("  PASS higher commission / slippage never improves equity")


def test_engine_short_window_rejected() -> None:
    try:
        sim_engine.run_backtest(_base_rules(), DAYS[0], DAYS[1], CONN)
    except sim_engine.EngineError:
        print("  PASS too-short windows are rejected")
        return
    raise AssertionError("short window should raise EngineError")


def main() -> None:
    setup_module()
    try:
        test_normalize_defaults_and_rejections()
        test_ruleset_persistence()
        test_hard_exchange_rules()
        test_parity_spot_and_expiry_calendar()
        test_engine_no_lookahead_and_european()
        test_engine_cost_sensitivity()
        test_engine_short_window_rejected()
        print("SIM RULES / ENGINE TESTS PASSED")
    finally:
        teardown_module()


if __name__ == "__main__":
    main()
