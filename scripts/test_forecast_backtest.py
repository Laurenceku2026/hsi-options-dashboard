"""Forecast walk-forward replay: pure arithmetic + in-app section smoke test.

Run: .venv/Scripts/python.exe scripts/test_forecast_backtest.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.TemporaryDirectory(prefix="hsi-fbt-")
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")
os.environ["HSI_DB_PATH"] = str(Path(_TMP.name) / "billing.sqlite3")
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"
os.environ["STRIPE_MODE"] = "test"
os.environ["STRIPE_SECRET_KEY"] = "sk_test_unit_dummy"  # NOT a real key

from hsi_dashboard import daily_forecast, forecast_backtest, store  # noqa: E402


def _feat(a=300.0, b=100.0, x=100.0, last=20000.0, rng=0.012):
    return json.dumps({"last_close": last, "realized_range_pct": rng,
                       "flow_a": a, "flow_b": b, "flow_x": x,
                       "bias": (a - b) / (a + b + x)})


def _row(d, pred_dir, anchor, close, *, dir_hit=1, cover=0.8, err=0.001,
         model="v1-range-flow", features=None):
    return {
        "d": d, "model": model, "anchor": anchor, "pred_high": anchor * 1.01,
        "pred_low": anchor * 0.99, "pred_close": anchor, "pred_dir": pred_dir,
        "actual_high": close * 1.005, "actual_low": close * 0.995,
        "actual_close": close, "dir_hit": dir_hit, "range_hit": 1 if cover >= 0.8 else 0,
        "range_cover": cover, "close_err": err,
        "features": features if features is not None else _feat(),
        "captured_at": "2026-12-17T09:15:00", "settled_at": "2026-12-17T16:40:00",
    }


def test_empty_replay():
    r = forecast_backtest.replay([])
    assert r["samples"] == 0 and r["per_day"] == [] and not r["sample_ok"]
    assert r["dir_hit_rate"] is None and r["strategy_return_pct"] is None
    print("  PASS empty replay")


def test_long_short_flat_arithmetic():
    # Day 1: up call, +1% actual -> +1%. Day 2: down call, +1% -> -1%.
    # Day 3: flat, -2% -> 0%. Buy&hold compounds 1.01*1.01*0.98.
    rows = [_row("20261201", "up", 20000, 20200),
            _row("20261202", "down", 20200, 20402),
            _row("20261203", "flat", 20402, 19993.96)]
    r = forecast_backtest.replay(rows)
    assert r["samples"] == 3
    assert r["per_day"][0]["pnl_pct"] == 1.0
    assert abs(r["per_day"][1]["pnl_pct"] + 1.0) < 1e-9
    assert r["per_day"][2]["position"] == 0.0 and r["flat_days"] == 1
    assert abs(r["per_day"][2]["equity"] - (1.01 * 0.99)) < 1e-9
    assert abs(r["benchmark_return_pct"] - ((1.01 * 1.01 * 0.98) - 1) * 100) < 1e-6
    assert r["dir_hit_rate"] == 1.0 and r["win_rate"] == 0.5
    assert r["max_drawdown_pct"] < 0 and not r["sample_ok"]
    print("  PASS long/short/flat arithmetic, benchmark, drawdown")


def test_sample_threshold_and_mae():
    rows = [_row(f"2026{i:04d}", "up", 20000, 20100,
                 cover=0.5, err=0.004) for i in range(1, 21)]
    r = forecast_backtest.replay(rows)
    assert r["samples"] == 20 and r["sample_ok"]
    assert abs(r["mae_close"] - 0.004) < 1e-9
    assert r["range_hit_rate"] == 0.0 and r["avg_range_cover"] == 0.5
    assert r["strategy_return_pct"] > 0 and r["equity_path"]
    print("  PASS 20-day threshold, MAE, range stats")


def test_bad_rows_skipped():
    rows = [_row("20261201", "up", 0, 100),
            {"d": "20261202", "anchor": 20000, "actual_close": None},
            _row("20261203", "up", 20000, 20200)]
    r = forecast_backtest.replay(rows)
    assert r["samples"] == 1 and r["per_day"][0]["d"] == "20261203"
    print("  PASS malformed rows skipped")


def test_settled_rows_from_db():
    conn = daily_forecast.connect()
    now = "2026-12-17T16:40:00"
    for d, pred in (("20261215", "up"), ("20261216", "down")):
        conn.execute(
            "INSERT OR REPLACE INTO daily_forecast_log "
            "(d, model, anchor, pred_high, pred_low, pred_close, pred_dir, "
            "actual_close, dir_hit, range_hit, range_cover, close_err, "
            "features, captured_at, settled_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (d, "v1-range-flow", 20000, 20200, 19800, 20000, pred, 20100,
             1, 1, 0.9, 0.005, "{}", "2026-12-17T09:15:00", now),
        )
    # Pending (unsettled) row must not leak into the replay.
    conn.execute(
        "INSERT OR REPLACE INTO daily_forecast_log "
        "(d, model, anchor, pred_high, pred_low, pred_close, pred_dir, "
        "features, captured_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("20261217", "v1-range-flow", 20100, 20300, 19900, 20100, "up",
         "{}", "2026-12-17T09:15:00"),
    )
    conn.commit()
    rows = forecast_backtest.settled_rows(conn)
    assert [r["d"] for r in rows] == ["20261215", "20261216"]
    assert len(forecast_backtest.settled_rows(conn, model="other")) == 0
    r = forecast_backtest.replay(rows)
    assert r["samples"] == 2 and not r["sample_ok"]
    conn.close()
    print("  PASS DB read excludes unsettled rows, model filter")


def test_flow_features_and_filters():
    rows = forecast_backtest.add_flow_features([
        _row("20261201", "up", 20000, 20200, features=_feat(a=400, b=50, x=50)),
        _row("20261202", "down", 20200, 20000, features=_feat(a=50, b=400, x=50)),
        _row("20261203", "flat", 20000, 20000, features=_feat(a=200, b=200, x=600)),
    ])
    assert [r["flow_state"] for r in rows] == ["a", "b", "balanced"]
    assert rows[2]["x_state"] == "heavy" and rows[0]["x_state"] == "light"
    assert [r["change_state"] for r in rows] == ["flat", "down", "up"]
    assert abs(rows[1]["d_bias"] + 1.4) < 0.01, rows[1]["d_bias"]
    assert len(forecast_backtest.filter_rows(rows, flow="a")) == 1
    assert len(forecast_backtest.filter_rows(rows, x="heavy")) == 1
    assert len(forecast_backtest.filter_rows(rows, change="down")) == 1
    groups = forecast_backtest.group_summary(rows, "flow_state")
    assert {g["group"] for g in groups} == {"a", "b", "balanced"}
    assert all(g["days"] == 1 for g in groups)
    print("  PASS A/B/X features, delta bias, filters, group summary")


def test_counterfactual_parameters():
    rows = forecast_backtest.add_flow_features([
        _row("20261201", "up", 20000, 20200, features=_feat(a=300, b=100, x=100)),
    ])
    f = forecast_backtest.parse_features(rows[0])
    original = daily_forecast.forecast_from_features({
        "last_close": f["last_close"], "realized_range_pct": f["realized_range_pct"],
        "bias": f["bias"],
    })
    base = forecast_backtest.counterfactual_rows(rows)[0]
    assert base["pred_dir"] == original["pred_dir"] == "up"
    assert abs(base["pred_close"] - original["pred_close"]) < 1e-6
    assert abs(base["pred_high"] - original["pred_high"]) < 1e-6
    flipped = forecast_backtest.counterfactual_rows(rows, w_b=6.0)[0]
    assert flipped["pred_dir"] == "down" and flipped["bias"] < 0
    widened = forecast_backtest.counterfactual_rows(rows, range_scale=2.0)[0]
    assert widened["pred_high"] - widened["pred_low"] > base["pred_high"] - base["pred_low"]
    res = forecast_backtest.replay(forecast_backtest.counterfactual_rows(rows, w_b=6.0))
    assert res["samples"] == 1 and res["per_day"][0]["position"] == -1.0
    print("  PASS default params reproduce v1; A/B/X weights and constants change predictions")


def test_app_section_renders():
    from streamlit.testing.v1 import AppTest
    store.init_db()
    email = "fbt@example.com"
    assert store.create_user(email, "Passw0rd!")[0]
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=120).run()
    at.session_state["acct_email"] = email
    at.run()
    btn = next((b for b in at.get("button") if getattr(b, "key", "") == "nav_sim"), None)
    assert btn is not None
    btn.click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    labels = [str(e.label) for e in at.get("expander")]
    assert any("預測回測" in x or "Forecast backtest" in x for x in labels), labels
    print("  PASS 回測 tab renders forecast backtest section")


def main():
    test_empty_replay()
    test_long_short_flat_arithmetic()
    test_sample_threshold_and_mae()
    test_bad_rows_skipped()
    test_settled_rows_from_db()
    test_flow_features_and_filters()
    test_counterfactual_parameters()
    test_app_section_renders()
    print("FORECAST BACKTEST TESTS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        _TMP.cleanup()
