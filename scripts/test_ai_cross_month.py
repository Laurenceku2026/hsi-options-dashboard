"""Cross-month totals in the global AI read (context, prompt, rule fallback)."""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("USE_MOCK_DATA", "true")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from hsi_dashboard.ai_insight import (  # noqa: E402
    _json_safe, _system_prompt, build_cross_month_totals, build_oic_context,
)
from hsi_dashboard.algorithm import (  # noqa: E402
    attach_oi_delta, compute_oic_columns, detect_resonance, find_walls,
)
from hsi_dashboard.i18n import board_label  # noqa: E402
from hsi_dashboard.mock_data import (  # noqa: E402
    mock_chain_for_expiry, mock_expiry_meta, mock_spot,
)
from hsi_dashboard import rule_insight, strike_view  # noqa: E402
from hsi_dashboard.technical import enrich_technicals  # noqa: E402
from hsi_dashboard.tick_flow import tick_source_summary  # noqa: E402
from hsi_dashboard.turnover_flow import build_flow_frame  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


def _kline():
    rng = np.random.default_rng(7)
    close = 22000 + np.cumsum(rng.normal(0, 45, 130))
    return pd.DataFrame({"time_key": range(len(close)), "close": close})


spot = mock_spot()
meta = mock_expiry_meta()
boards = [type("B", (), {"label": r.board_label, "strike_time": r.strike_time})()
          for r in meta.itertuples()]
chains = [mock_chain_for_expiry(b.strike_time, spot) for b in boards]
proc = [compute_oic_columns(attach_oi_delta(c, None)) for c in chains]
walls = [find_walls(d, spot) for d in proc]
resonance = detect_resonance(walls)
kline = enrich_technicals(_kline())

print("== build_cross_month_totals ==")
cm = build_cross_month_totals(boards=boards, processed=proc, buy_ratio=0.5,
                              value_col="turnover")
check(cm["available"] is True, "available")
check(cm["metric"] == "turnover_hkd", "metric follows AI value_col")
check(cm["neutral_policy"] == "split_half_between_bullish_and_bearish", "neutral policy labelled")
check(cm["net_formula"] == "(LC+SP)-(LP+SC)", "net formula labelled")
b = cm["bucket_totals"]
check(set(b) >= {"lc", "sp", "lp", "sc"}, "four direction buckets")
check(abs(sum(b.values()) - cm["grand_total"]) < 0.05, "grand total = sum of buckets")
check(abs(cm["net"] - ((b["lc"] + b["sp"]) - (b["lp"] + b["sc"]))) < 0.05,
      "net = (LC+SP)-(LP+SC)")
check(abs(cm["bullish"] + cm["bearish"] - cm["grand_total"]) < 0.05,
      "bullish + bearish = grand total")
check(len(cm["by_month"]) == len(boards), "one row per expiry month")
for k in ("lc", "sp", "lp", "sc", "total"):
    check(abs(sum(float(m[k]) for m in cm["by_month"]) - float(b.get(k, cm["grand_total"])))
          < (0.05 if k != "total" else 0.05), f"month rows add to total: {k}")
check(abs(sum(float(m["total_share_pct"]) for m in cm["by_month"]) - 100.0) < 0.5,
      "month shares add to 100%")
check("SAME A/B/X traded flow" in cm["note"] and "Never add" in cm["note"],
      "note states same-source / never-add rule")

print("== agrees with the chart aggregation ==")
frame = strike_view.monthly_totals(proc, boards, buy_ratio=0.5, metric="turnover",
                                   group="strike", class_by="direction")
row = frame[frame["expiry"] == strike_view.TOTAL_ROW].iloc[0]
check(abs(float(row["total"]) - cm["grand_total"]) < 0.05, "chart grand total = AI context total")
check(abs(float(row["net"]) - cm["net"]) < 0.05, "chart net = AI context net")
cmv = build_cross_month_totals(boards=boards, processed=proc, buy_ratio=0.5,
                               value_col="volume")
check(cmv["metric"] == "volume_contracts", "volume selector switches unit")
check(cmv["grand_total"] != cm["grand_total"], "volume and turnover totals differ")

print("== context + prompt ==")
ctx = build_oic_context(
    board_label=board_label(boards[0].label), expiry=boards[0].strike_time[:10],
    spot=spot, walls=walls[0], df=proc[0], resonance=resonance,
    bull_ratio=0.5, buy_ratio=0.5, resonance_line="共振測試",
    tech_hint="技術提示測試", flow=build_flow_frame(proc[0], 0.5, value_col="turnover"),
    kline=kline, value_col="turnover",
    tick_summary=tick_source_summary([proc[0]]), scope="global",
    cross_month_totals=cm,
)
check(ctx["cross_month_totals"] == cm, "context carries the block")
check(len(_json_safe(ctx)) == len(ctx), "json-safe keeps every key")
payload = json.dumps(_json_safe(ctx), ensure_ascii=False, indent=2)
check('"cross_month_totals"' in payload and '"by_month"' in payload, "payload includes block")
check(len(payload) > 1000, "payload non-trivial")
rules = "\n".join(ctx["data_rules"])
check("aggregation, NOT a new source" in rules, "data_rules forbids new-source reading")
check("split neutral half up / half down" in rules, "data_rules explains neutral difference")
check("NEVER add it to abx_profile, OIC stock" in rules, "data_rules forbids adding")
base = build_oic_context(
    board_label=board_label(boards[0].label), expiry=boards[0].strike_time[:10],
    spot=spot, walls=walls[0], df=proc[0], resonance=resonance,
    bull_ratio=0.5, buy_ratio=0.5, resonance_line="共振測試",
    tech_hint="技術提示測試", flow=build_flow_frame(proc[0], 0.5, value_col="turnover"),
    kline=kline, value_col="turnover",
)
check(base["cross_month_totals"] == {"available": False},
      "older callers degrade to available=False")
for lang in ("zh-Hant", "en"):
    s = _system_prompt(lang)
    check("cross_month_totals" in s, f"prompt {lang} mentions cross_month_totals")
    check("by_month" in s, f"prompt {lang} asks for by_month")
    check("不可相加" in s if lang.startswith("zh") else "NEVER add" in s,
          f"prompt {lang} keeps the hard rule")

print("== rule fallback ==")
original = rule_insight.get_lang
try:
    for lang, needle in (("zh-Hant", "全市場合計"), ("en", "Cross-month totals")):
        rule_insight.get_lang = lambda l=lang: l
        text = rule_insight.generate_rule_insight(ctx)
        check(needle in text, f"fallback {lang} includes cross-month line")
        check(f"{cm['net']:+,.0f}" in text, f"fallback {lang} quotes the net")
finally:
    rule_insight.get_lang = original

print("PASS", ok, "checks")
