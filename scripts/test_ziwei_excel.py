"""Regression test: Ziwei_Crosscheck is a replayable Excel snapshot.

Verifies the dual-name labels and the audit columns (generated time, basis,
user override, match, readiness, missing-data reason) in the real workbook.

Run from the project root:
    .venv/Scripts/python.exe scripts/test_ziwei_excel.py
"""

from __future__ import annotations

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("USE_MOCK_DATA", "true")

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from hsi_dashboard.algorithm import (  # noqa: E402
    attach_oi_delta,
    compute_oic_columns,
    find_walls,
)
from hsi_dashboard.export_excel import build_workbook  # noqa: E402
from hsi_dashboard.i18n import t  # noqa: E402
from hsi_dashboard.mock_data import (  # noqa: E402
    mock_chain_for_expiry,
    mock_expiry_meta,
    mock_spot,
)
from hsi_dashboard.tick_flow import tick_source_summary  # noqa: E402
from hsi_dashboard.ziwei_auto import build_ziwei_suggestions  # noqa: E402


def main() -> None:
    st.session_state["lang"] = "zh-Hant"
    spot = mock_spot()
    meta = mock_expiry_meta()
    boards = [
        type("B", (), {"label": r.board_label, "strike_time": r.strike_time})()
        for r in meta.itertuples()
    ]
    chains = [mock_chain_for_expiry(b.strike_time, spot) for b in boards]
    proc = [compute_oic_columns(attach_oi_delta(c, None)) for c in chains]
    walls = [find_walls(d, spot) for d in proc]

    kline = pd.DataFrame(
        {
            "time_key": range(130),
            "close": [22000.0 + i * 3 for i in range(130)],
        }
    )
    ctx = build_ziwei_suggestions(
        processed=proc,
        walls_list=walls,
        resonance_aligned=True,
        kline=kline,
        spot=spot,
        tick_summary=tick_source_summary(proc),
        session_ok=True,
        has_delta_oi=True,
    )
    rows = ctx["rows"]

    # Force a deterministic user override that differs from the suggestion.
    wealth_suggested = t(
        next(r for r in rows if r["palace"] == "wealth")["suggested"]
    )
    override = "觀望" if wealth_suggested != "觀望" else "吉"
    generated = "2026-12-07 14:30 HKT"

    xlsx = build_workbook(
        lang="zh-Hant",
        spot=spot,
        boards=boards,
        processed=proc,
        walls_list=walls,
        resonance_text="三盤共振",
        endpoint="mock",
        fetched_at="2026-12-07 14:00 HKT",
        source="mock",
        ziwei_rows=rows,
        ziwei_meta={
            "generated_at": generated,
            "scope": "volume",
            "current": {"wealth": override},
        },
    )

    book = pd.read_excel(io.BytesIO(xlsx), sheet_name="Ziwei_Crosscheck")
    assert len(book) == 8, len(book)
    cols = list(book.columns)
    for expected in (
        "生成時間 (HK)",
        "口徑",
        "宮位",
        "自動建議",
        "目前標籤",
        "一致",
        "就緒",
        "缺數據原因",
    ):
        assert expected in cols, (expected, cols)

    names = book["宮位"].astype(str).tolist()
    assert "資金流（原：財帛）" in names, names
    assert set(book["口徑"].astype(str).unique()) == {"成交量"}, book["口徑"].unique()
    assert set(book["生成時間 (HK)"].astype(str).unique()) == {generated}

    wrow = book[book["宮位"].astype(str).str.contains("資金流")].iloc[0]
    assert wrow["目前標籤"] == override, wrow
    assert wrow["一致"] == t("ziwei_match_no"), wrow
    assert wrow["就緒"] in (t("ziwei_ready_yes"), t("ziwei_ready_no")), wrow

    print("OK  Ziwei_Crosscheck columns:", cols)
    print("OK  rows:", len(book), "readiness:", ctx["readiness"])
    print("ALL ZIWEI EXCEL TESTS PASSED")


if __name__ == "__main__":
    main()
