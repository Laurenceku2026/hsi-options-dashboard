"""Regression test: i18n placeholders must never blank the dashboard.

Bug reproduced on 2026-12-07: app.py passed ``total="—", sample="—"`` into
``turnover_source_tick``, whose template contains ``{sample:,}``. Python's
str.format raises ``ValueError: Cannot specify ',' with 's'`` on a string,
which crashed the whole Streamlit app at import time.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from hsi_dashboard.i18n import t  # noqa: E402
from hsi_dashboard.tick_flow import tick_source_summary  # noqa: E402


def main() -> None:
    # 1. Normal numeric formatting still works (thousands separator).
    zh = t("turnover_source_tick", real=25, total=34, sample=1234)
    assert "1,234" in zh, zh
    assert "25/34" in zh, zh
    print("OK  numeric:", zh)

    # 2. English template works too.
    st.session_state["lang"] = "en"
    en = t("turnover_source_tick", real=8, total=34, sample=9876)
    assert "9,876" in en and "contracts" in en, en
    print("OK  intl   :", en)
    st.session_state["lang"] = "zh-Hant"

    # 3. The exact crashing call: string values must degrade, not raise.
    degraded = t("turnover_source_tick", real=1, total="—", sample="—")
    assert isinstance(degraded, str) and degraded
    assert "—" in degraded, degraded
    print("OK  degrade:", degraded)

    # 4. Mixed case: numeric sample + string total.
    mixed = t("turnover_source_tick", real=3, total="—", sample=500)
    assert "500" in mixed and mixed, mixed
    print("OK  mixed  :", mixed)

    # 5. Templates without kwargs are untouched.
    assert t("turnover_source_proxy").startswith("方向來源")
    print("OK  no-kwargs")

    # 6. End-to-end: the Excel export path with REAL tick data (the branch that
    #    crashed in production). Mock-mode AppTests never reached it because
    #    a_pct is absent there -> real == 0 -> proxy branch.
    def _chain(codes):
        return pd.DataFrame(
            {
                "a_pct": [0.7] * len(codes),
                "b_pct": [0.3] * len(codes),
                "x_pct": [0.0] * len(codes),
                "tick_sample": [120] * len(codes),
                "code": codes,
            }
        )

    processed = [
        _chain([f"C{i}" for i in range(25)]),
        _chain([f"N{i}" for i in range(22)]),
        _chain([f"Q{i}" for i in range(8)]),
    ]
    src_all = tick_source_summary(processed)
    assert src_all["real"] == 55 and src_all["total"] == 55, src_all
    assert src_all["tick_sample"] == 6600, src_all
    source_text = (
        t(
            "turnover_source_tick",
            real=src_all["real"],
            total=src_all["total"],
            sample=src_all["tick_sample"],
        )
        if src_all["real"] > 0
        else t("turnover_source_proxy")
    ).replace("**", "")
    assert "6,600" in source_text and "55/55" in source_text, source_text
    # The template itself contains a full-width dash in "（LV2）— 本盤",
    # so only assert the *placeholder* slots were filled with numbers.
    assert "共 — 筆" not in source_text and "/—" not in source_text, source_text
    print("OK  export :", source_text)

    print("\nALL I18N FORMAT TESTS PASSED")


if __name__ == "__main__":
    main()
