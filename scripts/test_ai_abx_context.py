"""Verify the A/B/X indicator cards are part of the AI insight context.

Run from the project root:
    .venv/Scripts/python.exe scripts/test_ai_abx_context.py
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("USE_MOCK_DATA", "true")

import numpy as np
import pandas as pd

from hsi_dashboard.abx_metrics import compute as abx_compute  # noqa: E402
from hsi_dashboard.ai_insight import (  # noqa: E402
    _abx_profile,
    _insight_api_payload,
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
import hsi_dashboard.rule_insight as rule_insight  # noqa: E402
from hsi_dashboard.rule_insight import generate_rule_insight  # noqa: E402
from hsi_dashboard.technical import enrich_technicals  # noqa: E402
from hsi_dashboard.tick_flow import tick_source_summary  # noqa: E402
from hsi_dashboard.turnover_flow import build_flow_frame  # noqa: E402

import hsi_dashboard.i18n as i18n  # noqa: E402


def _kline() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    close = 22000 + np.cumsum(rng.normal(0, 45, 130))
    return pd.DataFrame({"time_key": range(len(close)), "close": close})


def _fixture():
    spot = mock_spot()
    meta = mock_expiry_meta()
    boards = [
        type("B", (), {"label": r.board_label, "strike_time": r.strike_time})()
        for r in meta.itertuples()
    ]
    chains = [mock_chain_for_expiry(b.strike_time, spot) for b in boards]
    proc = [compute_oic_columns(attach_oi_delta(c, None)) for c in chains]
    walls = [find_walls(d, spot) for d in proc]
    return spot, boards, proc, walls, detect_resonance(walls), enrich_technicals(_kline())


def test_abx_profile_matches_cards():
    spot, boards, proc, walls, _, _ = _fixture()
    p = _abx_profile(proc[0], 0.5, value_col="turnover")
    m = abx_compute(proc[0], 0.5, value_col="turnover")
    assert p["available"] is True, p
    assert abs(p["a_pct"] - round(m["a"], 1)) < 0.05
    assert abs(p["b_pct"] - round(m["b"], 1)) < 0.05
    assert abs(p["x_pct"] - round(m["x"], 1)) < 0.05
    assert abs(p["a_pct"] + p["b_pct"] + p["x_pct"] - 100.0) < 1.0
    assert abs(p["strength_a_over_a_plus_b_pct"] - m["strength"] * 100) < 0.05
    assert p["state"] in ("a_dominant", "b_dominant", "balanced")
    bias = (m["a"] - m["b"]) / (m["a"] + m["b"] + m["x"])
    assert abs(p["bias_a_minus_b"] - round(bias, 3)) < 0.001
    expected = "a_dominant" if bias > 0.08 else ("b_dominant" if bias < -0.08 else "balanced")
    assert p["state"] == expected
    assert p["contracts_total"] == m["total"] and p["tick_contracts"] == m["real"]
    for key in ("bullish_side_net", "bull_bear_ratio", "dominant_c_com",
                "top3_strike_concentration_pct", "tick_coverage_pct", "x_high"):
        assert key in p, key
    assert "A+B+X=100" in p["note"] and "NEVER add" in p["note"]
    assert json.dumps(_json_safe(p), ensure_ascii=False)
    # Reusing an already-built flow frame must give byte-identical numbers.
    reused = _abx_profile(proc[0], 0.5, value_col="turnover",
                          flow=build_flow_frame(proc[0], 0.5, value_col="turnover"))
    assert reused == p, (reused, p)
    print("OK  abx_profile == dashboard indicator cards (flow reuse identical)")


def test_context_carries_abx():
    spot, boards, proc, walls, resonance, kline = _fixture()
    overview = build_tri_board_overview(
        boards=boards, processed=proc, walls_list=walls, value_col="turnover", buy_ratio=0.5)
    profiles = build_board_profiles(
        boards=boards, processed=proc, walls_list=walls, spot=spot,
        value_col="turnover", buy_ratio=0.5)
    ctx = build_oic_context(
        board_label=board_label(boards[0].label),
        expiry=str(boards[0].strike_time)[:10],
        spot=spot, walls=walls[0], df=proc[0], resonance=resonance,
        bull_ratio=0.5, buy_ratio=0.5, resonance_line="共振測試", tech_hint="技術提示",
        flow=build_flow_frame(proc[0], 0.5, value_col="turnover"),
        kline=kline, value_col="turnover", board_overview=overview,
        tick_summary=tick_source_summary(proc), board_profiles=profiles, scope="global",
    )
    assert ctx["scope"] == "global"
    assert ctx["abx_profile"]["available"] is True
    assert ctx["abx_profile"]["a_pct"] == profiles[0]["abx_profile"]["a_pct"], "front-month card reused"
    for p in profiles:
        assert p["abx_profile"]["available"] is True
    for row in overview:
        for key in ("a_pct", "b_pct", "x_pct", "abx_state"):
            assert key in row, key
        assert row["a_pct"] is not None
    assert all(k in ctx["tag_legend"] for k in ("A", "B", "X"))
    rules = " ".join(ctx["data_rules"])
    assert "abx_profile" in rules and "DIFFERENT splits" in rules
    assert "A-dominant does not automatically mean bullish" in rules
    payload = json.dumps(_json_safe(ctx), ensure_ascii=False)
    assert '"abx_profile"' in payload and '"a_pct"' in payload
    print("OK  context / board_profiles / overview / data_rules carry A/B/X (",
          len(payload), "json chars)")


def test_prompts_and_payload():
    zh, en = _system_prompt("zh"), _system_prompt("en")
    for text, tag in ((zh, "zh"), (en, "en")):
        assert "abx_profile" in text, tag
        assert "a_dominant" in text, tag
        assert "flow_profile" in text, tag
    assert "不可相加" in zh and "NEVER add" in en
    assert "四維" in zh and "FOUR dimensions" in en
    assert "操作建議" in zh and "Action ideas" in en
    assert "scope=global" in zh and "scope=global" in en
    payload = _insight_api_payload("deepseek-chat", "zh", {"abx_profile": {"a_pct": 55.0}})
    assert "abx_profile" in json.dumps(payload, ensure_ascii=False)
    assert payload["thinking"] == {"type": "disabled"}
    print("OK  bilingual prompts + API payload mention abx_profile")


def test_rule_fallback_and_note():
    spot, boards, proc, walls, resonance, kline = _fixture()
    overview = build_tri_board_overview(
        boards=boards, processed=proc, walls_list=walls, value_col="turnover", buy_ratio=0.5)
    ctx = build_oic_context(
        board_label=board_label(boards[0].label),
        expiry=str(boards[0].strike_time)[:10],
        spot=spot, walls=walls[0], df=proc[0], resonance=resonance,
        bull_ratio=0.5, buy_ratio=0.5, resonance_line="共振", tech_hint="提示",
        flow=build_flow_frame(proc[0], 0.5, value_col="turnover"),
        kline=kline, value_col="turnover", board_overview=overview,
        tick_summary=tick_source_summary(proc),
    )
    original_i18n, original_rule = i18n.get_lang, rule_insight.get_lang
    try:
        i18n.get_lang = rule_insight.get_lang = lambda: "zh-Hant"
        zh = generate_rule_insight(ctx)
        assert "A/B/X 指標卡" in zh and "A 主動買" in zh and "三盤 A/B/X 對照" in zh
        i18n.get_lang = rule_insight.get_lang = lambda: "en"
        en = generate_rule_insight(ctx)
        assert "A/B/X cards" in en and "A aggressive buy" in en and "Cross-board A/B/X" in en
        for lang in ("zh-Hant", "en"):
            i18n.get_lang = rule_insight.get_lang = lambda l=lang: l
            assert "A/B/X" in i18n.t("ai_abx_note")
            assert i18n.t("ai_abx_note").strip()
    finally:
        i18n.get_lang, rule_insight.get_lang = original_i18n, original_rule
    print("OK  rule fallback + ai_abx_note bilingual")


def main() -> None:
    test_abx_profile_matches_cards()
    test_context_carries_abx()
    test_prompts_and_payload()
    test_rule_fallback_and_note()
    print("AI ABX CONTEXT TESTS PASSED")


if __name__ == "__main__":
    main()
