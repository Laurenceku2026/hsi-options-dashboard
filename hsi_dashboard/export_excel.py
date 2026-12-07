"""Build a multi-sheet Excel workbook from the current dashboard snapshot.

Sheets
------
* ``概覽 / Overview`` — metadata, spot, walls and resonance.
* One ``<board>_流向`` sheet per board — A/B/X turnover + volume flow by strike.
* One ``<board>_淨額`` sheet per board — LC−SP vs LP−SC net table.
* One ``<board>_明細`` sheet per board — contract-level detail (OI/OIC/ΔOI/tags).
* One ``<board>_ABX`` sheet per board — contract-level A/B/X +
  ``C Com`` direction label table, split into CALL / PUT blocks.
* ``Ziwei_Crosscheck`` — the 8 data-backed check items with suggested tags,
  evidence, user overrides, readiness and export snapshot metadata.

Only the in-memory snapshot is exported; nothing is fetched here. The worker
uses ``openpyxl`` via pandas' ``to_excel`` and returns bytes for st.download_button.
"""

from __future__ import annotations

import io
from typing import Dict, List

import pandas as pd

from .algorithm import walls_dataframe
from .contract_abx import contract_abx_table, label_fill, split_blocks
from .i18n import board_label, palace_full, t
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


def _abx_sheet_name(label: str) -> str:
    return f"D_{label}_ABX"[:31]


def _write_abx_sheet(writer, sheet_name: str, table: pd.DataFrame) -> None:
    """Write the contract-level A/B/X table as CALL / PUT blocks with colour.

    Writes a block title row, a header row and one row per contract, and
    colours the ``C Com`` cells.
    """
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    ws = writer.book.create_sheet(sheet_name)
    writer.sheets[sheet_name] = ws

    headers = [
        t("abx_col_code"),
        t("chart_strike"),
        t("abx_col_n"),
        t("abx_col_a"),
        t("abx_col_b"),
        t("abx_col_x"),
        t("abx_col_com"),
        t("abx_col_turnover"),
        t("abx_col_volume"),
        t("abx_col_source"),
    ]
    keys = ["code", "strike_price", "N", "A", "B", "X", "C Com", "turnover", "volume", "source"]
    com_col = keys.index("C Com") + 1
    head_fill = PatternFill("solid", fgColor="E7E6E6")

    for otype, block in split_blocks(table):
        title = t("abx_call_block") if otype == "CALL" else t("abx_put_block")
        ws.append([title])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True, size=12)
        ws.append(headers)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=ws.max_row, column=c)
            cell.font = Font(bold=True)
            cell.fill = head_fill
        for _, rec in block.iterrows():
            ws.append([rec[k] for k in keys])
            fill = label_fill(rec["C Com"])
            if fill != "FFFFFF":
                cell = ws.cell(row=ws.max_row, column=com_col)
                cell.fill = PatternFill("solid", fgColor=fill)
                cell.font = Font(
                    bold=True,
                    color="FFFFFF" if fill == "5B9BD5" else "000000",
                )
        ws.append([None])

    for i, width in enumerate((28, 12, 10, 12, 12, 12, 14, 18, 12, 10), start=1):
        ws.column_dimensions[get_column_letter(i)].width = width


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
    ziwei_rows: list | None = None,
    ziwei_meta: dict | None = None,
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

            abx = contract_abx_table(df, value_col=value_col, buy_ratio=buy_ratio)
            _write_abx_sheet(writer, _abx_sheet_name(board.label), abx)

        if ziwei_rows:
            meta = ziwei_meta or {}
            generated = meta.get("generated_at", "")
            scope = t(f"ziwei_scope_{meta.get('scope', 'turnover')}")
            current_map = meta.get("current", {})
            zrows = []
            for r in ziwei_rows:
                suggested = t(r["suggested"])
                current = current_map.get(r["palace"], "")
                reason = t(r["reason"]) if r.get("reason") else ""
                match = (
                    t("ziwei_match_yes") if current and current == suggested
                    else t("ziwei_match_no") if current else ""
                )
                zrows.append(
                    {
                        t("ziwei_col_generated"): generated,
                        t("ziwei_col_scope"): scope,
                        t("ziwei_col_palace"): palace_full(r["palace"]),
                        t("ziwei_col_metric"): t(r["metric"]),
                        t("ziwei_col_value"): r["value"],
                        t("ziwei_col_suggest"): suggested,
                        t("ziwei_col_current"): current,
                        t("ziwei_col_match"): match,
                        t("ziwei_col_ready"): (
                            t("ziwei_ready_yes") if r.get("ready", True)
                            else t("ziwei_ready_no")
                        ),
                        t("ziwei_col_reason"): reason or "—",
                    }
                )
            pd.DataFrame(zrows).to_excel(
                writer, sheet_name="Ziwei_Crosscheck", index=False
            )

    return buf.getvalue()
