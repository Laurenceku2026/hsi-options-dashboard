"""Logic test for data-driven Zi Wei suggestions (no Streamlit needed).

    .venv/Scripts/python.exe scripts/test_ziwei_auto.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hsi_dashboard.ziwei_auto import (  # noqa: E402
    AUTO_PALACES,
    BAD,
    GOOD,
    WAIT,
    build_ziwei_suggestions,
)


class _Walls:
    nearest_resistance = 22600.0
    nearest_support = 21800.0
    resistance_strikes = [22600.0]
    support_strikes = [21800.0]


def _chain() -> pd.DataFrame:
    return pd.DataFrame(
        [
            dict(option_type="CALL", strike_price=22250, last_price=120,
                 prev_close_price=100, turnover=1000, volume=10),
            dict(option_type="CALL", strike_price=22300, last_price=80,
                 prev_close_price=100, turnover=2000, volume=20),
            dict(option_type="PUT", strike_price=22150, last_price=90,
                 prev_close_price=100, turnover=3000, volume=30),
            dict(option_type="PUT", strike_price=22200, last_price=110,
                 prev_close_price=100, turnover=4000, volume=40),
            dict(option_type="CALL", strike_price=22400, last_price=100,
                 prev_close_price=100, turnover=500, volume=5),
        ]
    )


def _kline() -> pd.DataFrame:
    n = 120
    closes = [
        20000.0 + (i * 10 if i % 2 == 0 else i * 10 - 25)
        for i in range(n)
    ]
    return pd.DataFrame({"time_key": range(n), "close": closes})


def main() -> None:
    processed = [_chain(), _chain(), _chain()]
    ctx = build_ziwei_suggestions(
        processed=processed,
        walls_list=[_Walls()],
        resonance_aligned=True,
        kline=_kline(),
        spot=22200.0,
        value_col="turnover",
        buy_ratio=0.5,
        strike_step=200.0,
        tick_summary={"real": 58, "total": 102},
        session_ok=True,
        has_delta_oi=True,
    )
    assert len(ctx["rows"]) == 8, ctx["rows"]
    assert set(ctx["suggestions"]) == set(AUTO_PALACES)
    assert ctx["posture"] in ("push", "steady", "guard")
    for row in ctx["rows"]:
        assert row["suggested"] in (GOOD, BAD, WAIT), row
        assert row["value"], row
        assert row["metric"].startswith("ziwei_m_"), row
        assert isinstance(row["ready"], bool), row
        assert row["ready"] or row["reason"].startswith("ziwei_r_"), row
    assert ctx["readiness"]["total"] == 8, ctx["readiness"]
    assert 0 <= ctx["readiness"]["ready"] <= 8
    assert len(ctx["readiness"]["missing"]) == 8 - ctx["readiness"]["ready"]
    print("OK  healthy ctx:", ctx["posture"], ctx["counts"], ctx["readiness"])
    for row in ctx["rows"]:
        print("   ", row["palace"], row["suggested"], row["value"])

    risk = build_ziwei_suggestions(
        processed=processed,
        walls_list=[_Walls()],
        resonance_aligned=False,
        kline=pd.DataFrame(),
        spot=22200.0,
        tick_summary={"real": 0, "total": 0},
        session_ok=False,
        has_delta_oi=False,
    )
    # Missing RSI / dOI / tick data is "insufficient data", NOT a bearish signal.
    assert risk["suggestions"]["health"] == WAIT, risk["suggestions"]
    health_row = next(r for r in risk["rows"] if r["palace"] == "health")
    assert not health_row["ready"] and health_row["reason"].startswith("ziwei_r_"), health_row
    assert risk["readiness"]["ready"] < 8, risk["readiness"]
    missing_palaces = {m["palace"] for m in risk["readiness"]["missing"]}
    assert {"health", "career", "friends"} <= missing_palaces, missing_palaces
    assert risk["posture"] in ("steady", "guard"), risk["posture"]
    print("OK  risk ctx:", risk["posture"], risk["counts"], risk["readiness"])
    print("ALL ZIWEI AUTO TESTS PASSED")


if __name__ == "__main__":
    main()
