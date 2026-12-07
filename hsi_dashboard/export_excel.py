"""Build a multi-sheet Excel workbook from the current dashboard snapshot.

Sheets
------
* ``概覽 / Overview`` — metadata, spot, walls and resonance.
* One ``<board>_流向`` sheet per board — A/B/X turnover + volume flow by strike.
* One ``<board>_淨額`` sheet per board — LC−SP vs LP−SC net table.
* One ``<board>_明細`` sheet per board — contract-level detail (OI/OIC/ΔOI/tags).

Only the in-memory snapshot is exported; nothing is fetched here. The worker
uses ``openpyxl`` via pandas' ``to_excel`` and returns bytes for st.download_button.
"""

from __future__ import annotations

import io
from typing import Dict, List

import pandas as pd

from .algorithm import walls_dataframe
from .i18n import board_label, t
from .tick_flow import tick_source_summary
from .turnover_flow import ALL_FLOWS, build_flow_frame, net_table

_BOARDS = ("near", "next", "quarter")
_FLOW_LABEL_KEYS = {
    "LC": "turnover_lc",
    "SP": "turnover_sp",
    "LP": "turnover_lp",
    "SC": "turnover_sc",
    "C_NEUTRAL": "turnover_cn",
    "P_NEUTRAL": "turnover_pn",
}


def _sheet_name(prefix: str, label: str, lang: str) -> str:
    """Excel sheet names: <=31 chars, no []:*?/\\."""
    suffix = {"zh": "流向", "en": "Flow"}.get(lang, "Flow")
    name = f"{prefix}_{label}_{suffix}"
    return name[:31]


def _overview_frame(lang: str, context: Dict) -> pd.DataFrame:
    rows = [
        (t("export_item_generated"), context.get("fetched_at", "")),
        (t("export_item_endpoint"), context.get("endpoint", "")),
        (t("metric_spot"), context.get("spot", "")),
        (t("export_item_source"), context.get("source", "")),
        (t("export_item_resonance"), context.get("resonance", "")),
    ]
    for board in _BOARDS:
        info = context.get("walls", {}).get(board, {})
        rows.append(
            (
                t("export_item_walls", board=board_label(board)),
                f"{t('top_call')}: {info.get('call', '—')} | {t('top_put')}: {info.get('put', '—')}",
            )
        )
    return pd.DataFrame(rows, columns=[t("export_col_item"), t("export_col_value")])


def build_workbook(
    *,
    lang: str,
    spot: float,
    boards,
    processed: List[pd.DataFrame],
    walls_list: list,
    resonance_text: str,
    endpoint: str,
    fetched_at: str,
    value_col: str = "turnover",
    buy_ratio: float = 0.5,
    strike_step: float = 200.0,
    source: str = "",
) -> bytes:
    """Return the .xlsx workbook as bytes."""
    walls_by_board: Dict[str, dict] = {}
    for board, walls in zip(boards, walls_list):
        walls_by_board[board.label] = {
            "call": ", ".join(f"{x:,.0f}" for x in walls.resistance_strikes) or "—",
            "put": ", ".join(f"{x:,.0f}" for x in walls.support_strikes) or "—",
        }

    context = {
        "fetched_at": fetched_at,
        "endpoint": endpoint,
        "spot": f"{spot:,.2f}",
        "source": source,
        "resonance": resonance_text,
        "walls": walls_by_board,
    }

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        overview = _overview_frame(lang, context)
        overview.to_excel(writer, sheet_name=t("export_sheet_overview"), index=False)

        for board, df in zip(boards, processed):
            flow = build_flow_frame(
                df, buy_ratio, value_col=value_col, strike_step=strike_step
            )
            flow_out = flow.rename(
                columns={
                    "strike_price": t("chart_strike"),
                    **{k: t(_FLOW_LABEL_KEYS[k]) for k in ALL_FLOWS},
                }
            )
            flow_out.to_excel(writer, sheet_name=_sheet_name("A", board.label, lang), index=False)

            net = net_table(flow).rename(
                columns={
                    "strike_price": t("chart_strike"),
                    "lc_sp": t("turnover_col_lc_sp"),
                    "lp_sc": t("turnover_col_lp_sc"),
                }
            )
            net.to_excel(writer, sheet_name=_sheet_name("B", board.label, lang), index=False)

            detail = walls_dataframe(df, spot)
            detail = detail[detail["open_interest"] > 0].copy()
            detail.to_excel(writer, sheet_name=_sheet_name("C", board.label, lang), index=False)

    return buf.getvalue()
