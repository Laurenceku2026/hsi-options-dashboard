"""A/B/X indicator cards are pure aggregations of the loaded chain data."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pandas as pd  # noqa: E402

from hsi_dashboard import abx_metrics  # noqa: E402


def _df() -> pd.DataFrame:
    # Two CALLs with real tick A/B/X shares, two PUTs without samples (proxy).
    return pd.DataFrame({
        "code": ["C1", "C2", "P1", "P2"],
        "option_type": ["CALL", "CALL", "PUT", "PUT"],
        "strike_price": [26000.0, 26200.0, 26000.0, 26200.0],
        "turnover": [1000.0, 3000.0, 500.0, 500.0],
        "volume": [10.0, 30.0, 5.0, 5.0],
        "last_price": [120.0, 80.0, 60.0, 90.0],
        "prev_close_price": [100.0, 100.0, 80.0, 70.0],
        "a_pct": [0.8, 0.2, float("nan"), float("nan")],
        "b_pct": [0.1, 0.7, float("nan"), float("nan")],
        "x_pct": [0.1, 0.1, float("nan"), float("nan")],
        "tick_sample": [500, 400, 0, 0],
    })


def main() -> None:
    m = abx_metrics.compute(_df(), 0.5, value_col="turnover", strike_step=200.0)
    assert m["ready"] is True
    assert abs(m["a"] + m["b"] + m["x"] - 100.0) < 0.5, m
    assert m["a"] > 0 and m["b"] > 0, m
    assert 0 <= m["strength"] <= 1, m
    assert 0 < m["top3"] <= 100, m
    assert m["real"] == 2 and m["total"] == 4, m
    assert m["com"] and m["com"] != "—", m
    assert m["ratio"] != "—", m
    print("OK  compute:", {k: (round(v, 2) if isinstance(v, float) else v)
                           for k, v in m.items() if k in
                           ("a", "b", "x", "net", "strength", "top3", "com", "ratio")})

    empty = abx_metrics.compute(pd.DataFrame(), 0.5)
    assert empty["ready"] is False and empty["com"] == "—"
    print("OK  empty degrades without raising")

    vol = abx_metrics.compute(_df(), 0.5, value_col="volume")
    assert vol["ready"] is True and vol["total"] == 4
    print("OK  volume metric")


if __name__ == "__main__":
    main()
