"""Pro-only review panel: error attribution, two calibrated bands, CSV export.

Read-only by design.  The panel never writes to ``daily_forecast_log`` and
never changes a trading rule; it only shows how the published research-arm
band has been wrong, so the friend can self-correct with the exported CSV.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from . import account_ui, hkex_daily, review_attribution
from .i18n import t


def _pct(v) -> str:
    return "—" if v is None else f"{float(v) * 100:.0f}%"


def _pts(v) -> str:
    return "—" if v is None else f"{float(v):+,.0f}"


def _band_table(rep: dict) -> pd.DataFrame:
    rows = []
    for key, label in (("baseline", t("rv_band_baseline")),
                       ("safe", t("rv_band_safe")),
                       ("aggressive", t("rv_band_aggressive"))):
        a = rep.get(key) or {}
        rows.append({
            t("rv_col_band"): label,
            t("rv_col_samples"): a.get("samples") or 0,
            t("rv_col_hit"): _pct(a.get("hit_rate")),
            t("rv_col_cover"): _pct(a.get("avg_cover")),
            t("rv_col_width"): "—" if a.get("avg_width") is None
                               else f"{float(a['avg_width']):,.0f}",
        })
    for s in rep.get("shrinks", []):
        rows.append({
            t("rv_col_band"): t("rv_band_shrink", k=f"{s['shrink']:.2f}"),
            t("rv_col_samples"): s.get("samples") or 0,
            t("rv_col_hit"): _pct(s.get("hit_rate")),
            t("rv_col_cover"): _pct(s.get("avg_cover")),
            t("rv_col_width"): "—" if s.get("avg_width") is None
                               else f"{float(s['avg_width']):,.0f}",
        })
    return pd.DataFrame(rows)


def _group_table(att: dict) -> pd.DataFrame:
    rows = []
    for r in att.get("by_attribute", []):
        rows.append({
            t("rv_group_col_key"): r["key"],
            t("rv_group_col_n"): r["n"],
            t("rv_group_col_hi"): _pts(r["hi_bias"]),
            t("rv_group_col_lo"): _pts(r["lo_bias"]),
            t("rv_group_col_scope"): t("rv_scope_group") if r["enough"]
                                     else t("rv_scope_global"),
        })
    return pd.DataFrame(rows)


def render_review_section() -> None:
    with st.expander(t("rv_title"), expanded=False):
        st.caption(t("rv_caption"))
        if not account_ui.is_pro():
            st.caption(t("rv_pro_only"))
            return
        try:
            conn = hkex_daily.connect()
            rows = review_attribution.error_rows(conn, arm="v2", days=120)
            att = review_attribution.attribution(rows)
            rep = review_attribution.replay(conn, arm="v2", days=120)
            conn.close()
        except Exception as exc:  # noqa: BLE001 - surface a broken read, never crash the page
            st.caption(f"{t('rv_empty')} ({exc})")
            return
        if not rows:
            st.caption(t("rv_empty"))
            return

        c1, c2, c3, c4 = st.columns(4)
        c1.metric(t("rv_n_settled"), len(rows))
        c2.metric(t("rv_n_tested"), rep.get("tested", 0))
        c3.metric(t("rv_hi_bias"), _pts(att["overall"].get("hi_bias")))
        c4.metric(t("rv_lo_bias"), _pts(att["overall"].get("lo_bias")))
        st.caption(t("rv_walk_caption", n=rep.get("min_train", 10)))

        st.markdown(f"**{t('rv_band_title')}**")
        st.dataframe(_band_table(rep), use_container_width=True, hide_index=True)

        st.markdown(f"**{t('rv_group_title')}**")
        g = _group_table(att)
        if g.empty:
            st.caption(t("rv_group_empty"))
        else:
            st.dataframe(g, use_container_width=True, hide_index=True, height=220)

        st.download_button(t("rv_export"),
                           data=review_attribution.export_review_csv(rows),
                           file_name="forecast_review.csv", mime="text/csv")
        st.caption(t("rv_note"))
