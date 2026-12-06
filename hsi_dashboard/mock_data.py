from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd


def mock_spot() -> float:
    return 22_272.0


def mock_expiry_meta() -> pd.DataFrame:
    base = date.today()
    rows = []
    for i, (label, days) in enumerate([("near", 25), ("next", 54), ("quarter", 115)]):
        d = base + timedelta(days=days)
        rows.append(
            {
                "strike_time": d.isoformat(),
                "option_expiry_date_distance": days,
                "expiration_cycle": "MONTH",
                "board_label": label,
            }
        )
    return pd.DataFrame(rows)


def mock_chain_for_expiry(strike_time: str, spot: float) -> pd.DataFrame:
    center = int(spot // 50) * 50
    strikes = np.arange(center - 30 * 50, center + 31 * 50, 50)
    rng = np.random.default_rng(abs(hash(strike_time)) % (2**32))
    rows = []
    yy = strike_time[2:4] + strike_time[5:7] + strike_time[8:10]
    for k in strikes:
        for opt, tag in [("CALL", "C"), ("PUT", "P")]:
            code = f"HK.HSI{yy}{tag}{int(k * 1000):08d}"
            oi = int(rng.integers(0, 3500))
            if opt == "CALL" and k > spot:
                oi = int(oi * rng.uniform(1.2, 2.5))
            if opt == "PUT" and k < spot:
                oi = int(oi * rng.uniform(1.2, 2.5))
            intrinsic = max(spot - k, 0) if opt == "CALL" else max(k - spot, 0)
            last = max(intrinsic + rng.uniform(50, 400), 1.0)
            prev = last * rng.uniform(0.85, 1.15)
            rows.append(
                {
                    "code": code,
                    "option_type": opt,
                    "strike_price": float(k),
                    "strike_time": strike_time,
                    "last_price": float(last),
                    "prev_close_price": float(prev),
                    "open_interest": float(oi),
                    "volume": float(rng.integers(0, 80)),
                    "turnover": float(rng.uniform(0, 5e6)),
                }
            )
    return pd.DataFrame(rows)


def mock_daily_kline() -> pd.DataFrame:
    rng = np.random.default_rng(42)
    n = 120
    close = mock_spot() + np.cumsum(rng.normal(0, 80, n))
    idx = pd.bdate_range(end=date.today(), periods=n)
    return pd.DataFrame(
        {
            "time_key": idx.strftime("%Y-%m-%d %H:%M:%S"),
            "close": close,
            "high": close + rng.uniform(20, 120, n),
            "low": close - rng.uniform(20, 120, n),
            "open": close + rng.normal(0, 40, n),
        }
    )