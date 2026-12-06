"""Check whether the Futu OpenD account has HK option LV2 (tick) permission.

Run on the same machine as OpenD (or through an SSH tunnel with FUTU_HOST set):

    python scripts/check_option_tick_permission.py

The script subscribes SubType.TICKER on one near-month HSI option code and
calls get_rt_ticker. A LUCKY result with ticker_direction values means LV2 is
available; a permission error means only LV1 is enabled.
"""

from __future__ import annotations

import os
import sys

from futu import OpenQuoteContext, RET_OK, SubType

HOST = os.environ.get("FUTU_HOST", "127.0.0.1")
PORT = int(os.environ.get("FUTU_PORT", 11111))


def main() -> int:
    try:
        from hsi_dashboard.config import underlying_code

        underlying = underlying_code()
    except Exception:
        underlying = "HK.800000"

    ctx = OpenQuoteContext(host=HOST, port=PORT)
    try:
        ret, snap = ctx.get_market_snapshot([underlying])
        if ret != RET_OK:
            print(f"[FAIL] Cannot get spot snapshot: {snap}")
            return 2
        spot = float(snap["last_price"].iloc[0])

        ret, exp = ctx.get_option_expiration_date(underlying)
        if ret != RET_OK:
            print(f"[FAIL] Cannot get option expiry: {exp}")
            return 2
        future = exp[exp["option_expiry_date_distance"] > 0]
        if future.empty:
            print("[FAIL] No future expiry found.")
            return 2
        expiry = str(future.iloc[0]["strike_time"])

        ret, chain = ctx.get_option_chain(underlying, start=expiry, end=expiry)
        if ret != RET_OK:
            print(f"[FAIL] Cannot get option chain: {chain}")
            return 2
        near = chain[(chain["strike_price"] >= spot - 150) & (chain["strike_price"] <= spot + 150)]
        if near.empty:
            near = chain
        code = str(near.iloc[0]["code"])
        print(f"[INFO] Underlying {underlying} spot {spot:,.0f}, expiry {expiry[:10]}, test code {code}")

        ret_sub, err = ctx.subscribe([code], [SubType.TICKER], subscribe_push=False)
        if ret_sub != RET_OK:
            print(f"[RESULT] LV2 tick NOT available (subscribe failed): {err}")
            print("[ACTION] Keep proxy A/B/X mode, or buy 'HK options & futures LV2' quote card.")
            return 1

        ret_tick, data = ctx.get_rt_ticker(code, num=10)
        if ret_tick != RET_OK:
            print(f"[RESULT] LV2 tick NOT available (get_rt_ticker failed): {data}")
            return 1

        if data is None or data.empty:
            print("[RESULT] Subscribe OK but no ticks returned (market closed or no trades). Permission likely OK.")
            return 0

        if "ticker_direction" not in data.columns:
            print("[RESULT] ticker_direction column missing — cannot compute real A/B/X.")
            return 1

        print("[RESULT] LV2 tick AVAILABLE. Sample:")
        print(data[["time", "price", "volume", "turnover", "ticker_direction"]].to_string(index=False))
        print("[ACTION] Can upgrade the dashboard to real A/B/X tick shares.")
        return 0
    finally:
        ctx.close()


if __name__ == "__main__":
    sys.exit(main())
