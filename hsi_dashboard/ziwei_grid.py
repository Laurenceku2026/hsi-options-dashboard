"""Manual Luo Shu 9-grid for Zi Wei cross-check with options (no automated chart)."""

from __future__ import annotations

from typing import List, Tuple

import streamlit as st

from hsi_dashboard.i18n import t

# Luo Shu numbers, row-major (top → bottom). Labels use palace-direction keys for i18n.
_GRID: Tuple[Tuple[Tuple[int, str], ...], ...] = (
    ((4, "palace_4"), (9, "palace_9"), (2, "palace_2")),
    ((3, "palace_3"), (5, "palace_5"), (7, "palace_7")),
    ((8, "palace_8"), (1, "palace_1"), (6, "palace_6")),
)

_MOOD_OPTIONS = ("ziwei_mood_neutral", "ziwei_mood_good", "ziwei_mood_bad", "ziwei_mood_wait")


def _mood_labels() -> List[str]:
    return [t(k) for k in _MOOD_OPTIONS]


def render_ziwei_section() -> None:
    st.sidebar.subheader(t("ziwei_header"))
    with st.sidebar.expander(t("ziwei_how_expander"), expanded=False):
        st.markdown(t("ziwei_how_body"))

    st.sidebar.caption(t("ziwei_grid_caption"))
    labels = _mood_labels()

    for row in _GRID:
        cols = st.sidebar.columns(3)
        for col, (num, palace_key) in zip(cols, row):
            with col:
                st.markdown(
                    f"<div style='text-align:center;font-size:0.75rem;font-weight:600;"
                    f"margin-bottom:2px;'>{num}<br/><span style='font-weight:400'>"
                    f"{t(palace_key)}</span></div>",
                    unsafe_allow_html=True,
                )
                st.selectbox(
                    t("ziwei_cell_mood", num=num),
                    labels,
                    index=0,
                    key=f"ziwei_mood_{num}",
                    label_visibility="collapsed",
                )

    st.sidebar.text_area(
        t("ziwei_help"),
        height=88,
        placeholder=t("ziwei_placeholder"),
        key="ziwei_notes",
    )
    st.sidebar.caption(t("ziwei_disclaimer"))