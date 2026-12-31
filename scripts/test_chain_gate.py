"""Regression tests for the shared Futu option-chain rate limiter / cache."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import types

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi-chain-gate-")
os.environ["HSI_CHAIN_CACHE_PATH"] = os.path.join(_TMP, "chain_cache.sqlite3")

from hsi_dashboard import chain_gate, data_fetcher  # noqa: E402


class FakeCtx:
    def __init__(self, fail_key=None, rate_limit_first=False):
        self.calls = []
        self.times = []
        self.fail_key = fail_key
        self.rate_limit_first = rate_limit_first

    def get_option_chain(self, code, start=None, end=None):
        self.calls.append((code, start, end))
        self.times.append(time.time())
        key = f"{code}|{start}|{end}"
        if key == self.fail_key:
            return -1, "获取期权链频率太高，请求失败，每30秒最多10次"
        if self.rate_limit_first and len(self.calls) == 1:
            return -1, "获取期权链频率太高，请求失败，每30秒最多10次"
        return 0, pd.DataFrame({"code": ["HK.1"], "strike_price": [22000.0],
                                "option_type": ["CALL"]})


def _reset():
    p = chain_gate.cache_path()
    for suffix in ("", ".lock", "-wal", "-shm"):
        try:
            os.remove(p + suffix)
        except OSError:
            pass
    chain_gate.WINDOW = 30.0
    chain_gate.MAX_CALLS = 8
    chain_gate.TTL = 900.0
    chain_gate.TTL_JITTER = 300.0
    chain_gate.MAX_WAIT = 35.0


def test_cache_hit_avoids_real_call():
    _reset()
    ctx = FakeCtx()
    ret, df = chain_gate.get_option_chain(ctx, "HK.800000", start="2026-12-30", end="2026-12-30")
    assert ret == 0 and len(df) == 1
    ret2, df2 = chain_gate.get_option_chain(ctx, "HK.800000", start="2026-12-30", end="2026-12-30")
    assert ret2 == 0 and df2.equals(df) and len(ctx.calls) == 1
    s = chain_gate.stats()
    assert s["cached_chains"] == 1 and s["calls_in_window"] == 1
    print("PASS cache hit avoids real call")


def test_sliding_window_pacing():
    _reset()
    chain_gate.WINDOW = 0.7
    chain_gate.MAX_CALLS = 3
    ctx = FakeCtx()
    for i in range(7):
        ret, _ = chain_gate.get_option_chain(ctx, "HK.800000", start=f"2027-01-{i+1:02d}",
                                             end=f"2027-01-{i+1:02d}")
        assert ret == 0
    assert len(ctx.calls) == 7
    for t in ctx.times:
        in_window = sum(1 for x in ctx.times if t <= x < t + chain_gate.WINDOW)
        assert in_window <= chain_gate.MAX_CALLS, (t, in_window)
    print("PASS sliding window pacing (<=3 calls / 0.7s)")


def test_external_rate_limit_retry():
    _reset()
    chain_gate.WINDOW = 0.25
    chain_gate.MAX_WAIT = 8.0
    ctx = FakeCtx(rate_limit_first=True)
    ret, df = chain_gate.get_option_chain(ctx, "HK.800000", start="2027-02-25", end="2027-02-25")
    assert ret == 0 and len(df) == 1 and len(ctx.calls) == 2
    print("PASS external rate-limit rejection is retried")


def test_fetch_market_data_keeps_other_boards():
    _reset()
    chain_gate.WINDOW = 0.25
    chain_gate.MAX_WAIT = 3.0
    fake = types.ModuleType("futu")
    fake.RET_OK = 0
    fake.AuType = types.SimpleNamespace(QFQ="qfq")
    fake.KLType = types.SimpleNamespace(K_DAY="day")
    exp = pd.DataFrame({
        "strike_time": ["2026-12-30", "2027-01-28", "2027-02-25", "2027-03-30"],
        "expiration_cycle": ["MONTH"] * 4,
        "option_expiry_date_distance": [12, 41, 69, 97],
    })

    class Ctx:
        def __init__(self, host=None, port=None):
            self.chain_calls = 0

        def close(self):
            pass

        def get_market_snapshot(self, codes):
            if len(codes) == 1 and codes[0].startswith("HK.800000"):
                return 0, pd.DataFrame({"last_price": [22000.0]})
            return 0, pd.DataFrame({
                "code": codes, "last_price": [1.0] * len(codes),
                "volume": [10] * len(codes), "option_open_interest": [5] * len(codes),
            })

        def get_option_expiration_date(self, code):
            return 0, exp

        def get_option_chain(self, code, start=None, end=None):
            self.chain_calls += 1
            return 0, pd.DataFrame({"code": ["HK.1"], "strike_price": [22000.0],
                                    "option_type": ["CALL"]})

        def request_history_kline(self, code, ktype=None, max_count=None, autype=None):
            return 0, pd.DataFrame(), None

    holder = {}

    def make_ctx(host=None, port=None):
        c = Ctx()
        holder["ctx"] = c
        return c

    fake.OpenQuoteContext = make_ctx
    sys.modules["futu"] = fake
    # Fail only the near-month board on every attempt; the other three succeed.
    fail_key = "HK.800000|2026-12-30|2026-12-30"
    real_gate = chain_gate.get_option_chain

    def partial(ctx, code, start=None, end=None, **kw):
        if f"{code}|{start}|{end}" == fail_key:
            return -1, "获取期权链频率太高，请求失败，每30秒最多10次"
        return real_gate(ctx, code, start, end, **kw)

    data_fetcher.get_option_chain = partial
    try:
        spot, boards, chains, kline, err = data_fetcher.fetch_market_data("127.0.0.1", 11111)
    finally:
        data_fetcher.get_option_chain = real_gate
        del sys.modules["futu"]
    assert err is None, err
    assert spot == 22000.0
    assert len(boards) == len(chains) == 3
    assert [b.strike_time for b in boards] == ["2027-01-28", "2027-02-25", "2027-03-30"]
    print("PASS partial board failure keeps 3 aligned boards (no whole-page error)")


def test_no_direct_chain_calls():
    for rel in ("hsi_dashboard/data_fetcher.py", "hsi_dashboard/flow_snapshot.py",
                "hsi_dashboard/futu_snapshot.py"):
        s = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        assert "ctx.get_option_chain" not in s, rel
        assert "get_option_chain(ctx," in s or "get_option_chain(ctx, code" in s, rel
    print("PASS all 4 call sites routed through the shared gate")


if __name__ == "__main__":
    test_cache_hit_avoids_real_call()
    test_sliding_window_pacing()
    test_external_rate_limit_retry()
    test_fetch_market_data_keeps_other_boards()
    test_no_direct_chain_calls()
    print("ALL PASS")
