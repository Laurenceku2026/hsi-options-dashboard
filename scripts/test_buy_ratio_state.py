"""Regression tests for the sidebar ``r`` coverage-state logic.

Run from anywhere:
    .venv/Scripts/python.exe scripts/test_buy_ratio_state.py
"""

from __future__ import annotations

import os
import sys

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault("USE_MOCK_DATA", "true")

import hsi_dashboard.i18n as i18n  # noqa: E402
from hsi_dashboard.tick_flow import (  # noqa: E402
    tick_coverage_state,
    tick_source_summary,
)


def _chain(real: int, total: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "code": [f"HK.{i}" for i in range(total)],
            "a_pct": [0.5 if i < real else float("nan") for i in range(total)],
            "b_pct": [0.3 if i < real else float("nan") for i in range(total)],
            "x_pct": [0.2 if i < real else float("nan") for i in range(total)],
            "tick_sample": [10 if i < real else 0 for i in range(total)],
        }
    )


def main() -> None:
    # 1. Pure state mapping: only full coverage disables r.
    empty = tick_coverage_state({"real": 0, "total": 0})
    assert empty["state"] == "empty" and empty["disabled"] is False, empty
    full = tick_coverage_state({"real": 102, "total": 102})
    assert full["state"] == "full" and full["disabled"] is True, full
    assert full["missing"] == 0, full
    part = tick_coverage_state({"real": 58, "total": 102})
    assert part["state"] == "partial" and part["missing"] == 44, part
    assert part["disabled"] is False, part
    none = tick_coverage_state({"real": 0, "total": 102})
    assert none["state"] == "none" and none["missing"] == 102, none
    assert none["disabled"] is False, none
    # Real-world guard: never disable when a single contract lacks ticks.
    edge = tick_coverage_state({"real": 101, "total": 102})
    assert edge["state"] == "partial" and edge["missing"] == 1, edge
    print("OK  state mapping: empty / full / partial / none / edge")

    # 2. Combined with the real chain summary (three boards together).
    assert tick_coverage_state(tick_source_summary([_chain(0, 34)]))["state"] == "none"
    assert tick_coverage_state(tick_source_summary([_chain(34, 34)]))["state"] == "full"
    mixed = tick_source_summary([_chain(20, 34), _chain(34, 34), _chain(4, 34)])
    cov = tick_coverage_state(mixed)
    assert cov["state"] == "partial", mixed
    assert cov["real"] == 58 and cov["total"] == 102 and cov["missing"] == 44, cov
    assert tick_coverage_state(tick_source_summary([]))["state"] == "empty"
    print("OK  chain summary -> state:", mixed, cov["state"])

    # 3. Every state caption formats cleanly in both languages.
    original = i18n.get_lang
    samples = {
        "empty": {"state": "empty", "real": 0, "total": 0, "missing": 0, "disabled": False},
        "full": {"state": "full", "real": 102, "total": 102, "missing": 0, "disabled": True},
        "partial": {"state": "partial", "real": 58, "total": 102, "missing": 44, "disabled": False},
        "none": {"state": "none", "real": 0, "total": 102, "missing": 102, "disabled": False},
    }
    try:
        for lang in ("zh-Hant", "en"):
            i18n.get_lang = lambda l=lang: l
            for state, ctx in samples.items():
                text = i18n.t(f"buy_ratio_state_{state}", **ctx)
                assert "{" not in text and "}" not in text, (lang, state, text)
                assert text.strip(), (lang, state)
            note = i18n.t("buy_ratio_note", mult=50)
            assert note.strip() and "{" not in note and "}" not in note, (lang, note)
    finally:
        i18n.get_lang = original
    print("OK  bilingual captions: 4 states + merged note, no format errors")

    # 4. Dead keys are gone; the three old captions were merged into one.
    for lang, messages in i18n._MESSAGES.items():
        assert "mock_toggle" not in messages, lang
        for dead in ("buy_ratio_hint", "buy_ratio_legacy_note", "sidebar_foot"):
            assert dead not in messages, (lang, dead)
        assert "buy_ratio_note" in messages, lang
    print("OK  dead keys removed, merged note present in", list(i18n._MESSAGES))
    print("BUY RATIO STATE TESTS PASSED")


if __name__ == "__main__":
    main()
