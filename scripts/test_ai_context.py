"""Verify the four-dimension AI context (OIC / A/B/X / ΔOI / technicals).

Run from the project root:
    .venv/Scripts/python.exe scripts/test_ai_context.py
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("USE_MOCK_DATA", "true")

import numpy as np
import pandas as pd

from hsi_dashboard.ai_insight import (  # noqa: E402
    _json_safe,
    _system_prompt,
    build_board_profiles,
    build_oic_context,
    build_tri_board_overview,
)
from hsi_dashboard.algorithm import (  # noqa: E402
    attach_oi_delta,
    compute_oic_columns,
    detect_resonance,
    find_walls,
)
from hsi_dashboard.i18n import board_label  # noqa: E402
from hsi_dashboard.mock_data import (  # noqa: E402
    mock_chain_for_expiry,
    mock_expiry_meta,
    mock_spot,
)
from hsi_dashboard.rule_insight import generate_rule_insight  # noqa: E402
from hsi_dashboard.technical import enrich_technicals  # noqa: E402
from hsi_dashboard.tick_flow import tick_source_summary  # noqa: E402
from hsi_dashboard.turnover_flow import build_flow_frame  # noqa: E402


def _kline() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    close = 22000 + np.cumsum(rng.normal(0, 45, 130))
    return pd.DataFrame({"time_key": range(len(close)), "close": close})


def main() -> None:
    spot = mock_spot()
    meta = mock_expiry_meta()
    boards = [
        type("B", (), {"label": r.board_label, "strike_time": r.strike_time})()
        for r in meta.itertuples()
    ]
    chains = [mock_chain_for_expiry(b.strike_time, spot) for b in boards]
    proc = [compute_oic_columns(attach_oi_delta(c, None)) for c in chains]
    walls = [find_walls(d, spot) for d in proc]
    resonance = detect_resonance(walls)
    kline = enrich_technicals(_kline())

    overview = build_tri_board_overview(
        boards=boards,
        processed=proc,
        walls_list=walls,
        value_col="turnover",
        buy_ratio=0.5,
    )
    assert len(overview) == 3, overview
    assert all("flow_bullish_pct" in x for x in overview)

    board, df, wall = boards[0], proc[0], walls[0]
    ctx = build_oic_context(
        board_label=board_label(board.label),
        expiry=board.strike_time[:10],
        spot=spot,
        walls=wall,
        df=df,
        resonance=resonance,
        bull_ratio=0.5,
        buy_ratio=0.5,
        resonance_line="共振測試",
        tech_hint="技術提示測試",
        flow=build_flow_frame(df, 0.5, value_col="turnover"),
        kline=kline,
        value_col="turnover",
        board_overview=overview,
        tick_summary=tick_source_summary([df]),
    )

    payload = json.dumps(_json_safe(ctx), ensure_ascii=False, indent=2)
    assert len(payload) > 1000
    for key in (
        "oic_profile",
        "flow_profile",
        "heatmap_profile",
        "technical_profile",
        "tri_board_overview",
        "tick_source",
        "data_rules",
    ):
        assert key in ctx, key
    assert ctx["flow_profile"]["available"] is True
    assert set(ctx["flow_profile"]["shares_pct"]) == {"bullish", "bearish", "neutral"}
    assert ctx["technical_profile"]["available"] is True
    assert ctx["technical_profile"]["rsi14"] is not None
    assert ctx["heatmap_profile"]["available"] is True
    assert len(ctx["tri_board_overview"]) == 3

    zh = _system_prompt("zh")
    en = _system_prompt("en")
    assert "無逐筆" not in zh and "no tick data" not in en.lower()
    assert "操作建議" in zh and "Action ideas" in en
    assert "不可相加" in zh and "NEVER add" in en
    assert "四維" in zh and "FOUR dimensions" in en

    rule = generate_rule_insight(ctx)
    assert "操作建議" in rule and "無逐筆" not in rule
    assert "A/B/X" in rule and "RSI14" in rule

    # Global read: one context covering all three boards in detail.
    profiles = build_board_profiles(
        boards=boards,
        processed=proc,
        walls_list=walls,
        spot=spot,
        value_col="turnover",
        buy_ratio=0.5,
    )
    assert len(profiles) == 3, len(profiles)
    for p in profiles:
        assert {"board", "expiry", "flow_profile", "heatmap_profile", "oic_profile", "tick_source"} <= set(p)
    gctx = build_oic_context(
        board_label="三盤全局",
        expiry=" / ".join(str(b.strike_time)[:10] for b in boards),
        spot=spot,
        walls=walls[0],
        df=proc[0],
        resonance=resonance,
        bull_ratio=0.5,
        buy_ratio=0.5,
        resonance_line="共振測試",
        tech_hint="技術提示測試",
        flow=build_flow_frame(proc[0], 0.5, value_col="turnover"),
        kline=kline,
        value_col="turnover",
        board_overview=overview,
        tick_summary=tick_source_summary(proc),
        board_profiles=profiles,
        scope="global",
    )
    assert gctx["scope"] == "global", gctx["scope"]
    assert len(gctx["board_profiles"]) == 3
    assert len(_json_safe(gctx)) == len(gctx)
    gjson = json.dumps(_json_safe(gctx), ensure_ascii=False)
    assert "board_profiles" in gjson and len(gjson) > len(payload)
    assert "scope=global" in zh and "scope=global" in en
    print("global ctx json chars:", len(gjson))

    print("CTX json chars:", len(payload))
    print("flow shares:", ctx["flow_profile"]["shares_pct"])
    print("heatmap mode:", ctx["heatmap_profile"]["mode"])
    print("rsi14:", ctx["technical_profile"]["rsi14"])
    print("tri-board:", [(x["board"], x["flow_bullish_pct"]) for x in overview])
    print("rule read chars:", len(rule))
    print("AI CONTEXT TESTS PASSED")


if __name__ == "__main__":
    main()
