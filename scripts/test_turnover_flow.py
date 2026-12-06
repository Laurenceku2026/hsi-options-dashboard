"""Quick logic test for turnover_flow (no Streamlit needed).

    python scripts/test_turnover_flow.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hsi_dashboard.turnover_flow import (  # noqa: E402
    ALL_FLOWS,
    FLOW_LC,
    FLOW_PN,
    FLOW_SC,
    FLOW_SP,
    build_flow_frame,
    flow_totals,
    net_table,
)


def main() -> None:
    df = pd.DataFrame(
        [
            dict(option_type="CALL", strike_price=22250, last_price=120, prev_close_price=100, turnover=1000, volume=10),
            dict(option_type="CALL", strike_price=22300, last_price=80, prev_close_price=100, turnover=2000, volume=20),
            dict(option_type="PUT", strike_price=22150, last_price=90, prev_close_price=100, turnover=3000, volume=30),
            dict(option_type="PUT", strike_price=22200, last_price=110, prev_close_price=100, turnover=4000, volume=40),
            dict(option_type="CALL", strike_price=22400, last_price=100, prev_close_price=100, turnover=500, volume=5),
        ]
    )
    flow = build_flow_frame(df, buy_ratio=0.5, value_col="turnover", strike_step=200)
    print("Flow frame:")
    print(flow.to_string(index=False))
    assert set(ALL_FLOWS).issubset(flow.columns)
    assert flow["strike_price"].is_monotonic_increasing

    # 22250 CALL up -> LC, 22300 CALL down -> SC; both bucket 22200
    bucket = flow[flow["strike_price"] == 22200].iloc[0]
    assert bucket[FLOW_LC] > 0, bucket
    assert bucket[FLOW_SC] > 0, bucket

    # 22150 PUT down -> LP, 22200 PUT up -> SP; both bucket 22000
    b2 = flow[flow["strike_price"] == 22000].iloc[0]
    assert b2[FLOW_SP] > 0, b2

    # 22400 CALL flat -> C_NEUTRAL, bucket 22400
    b3 = flow[flow["strike_price"] == 22400].iloc[0]
    assert b3["C_NEUTRAL"] == 500, b3

    totals = flow_totals(flow)
    print("Totals:", totals)
    assert abs(totals["bullish"] + totals["bearish"] + totals["neutral"] - 10500) < 1e-6

    # Real A/B/X columns take precedence
    df2 = pd.DataFrame(
        [
            dict(
                option_type="CALL",
                strike_price=22200,
                last_price=100,
                prev_close_price=100,
                turnover=1000,
                volume=10,
                a_pct=80,
                b_pct=20,
                x_pct=0,
            )
        ]
    )
    flow2 = build_flow_frame(df2, buy_ratio=0.0, value_col="turnover", strike_step=200)
    assert flow2.iloc[0][FLOW_LC] == 800, flow2
    assert flow2.iloc[0][FLOW_SP] == 0

    table = net_table(flow)
    print("Net table:")
    print(table.to_string(index=False))
    assert len(table) == len(flow)
    print("ALL TESTS PASSED")


if __name__ == "__main__":
    main()
