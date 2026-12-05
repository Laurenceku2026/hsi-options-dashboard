"""Manual Zi Wei twelve-palace tags for options cross-check (no automated chart)."""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple, Union

import streamlit as st

from hsi_dashboard.i18n import t

# Classic chart face (示範：命宮在午位)；實盤命盤會整盤旋轉，此處固定版面供「當日手標」。
RowCell = Union[str, None]
PalaceRow = Sequence[RowCell]

_PALACE_FACE: Tuple[PalaceRow, ...] = (
    ("parents", "ming", "siblings"),
    ("fortune", None, "spouse"),
    ("property", "CENTER", "children"),
    ("career", "friends", "travel", "wealth"),
    (None, None, "health", None, None),
)

_MOOD_OPTIONS = ("ziwei_mood_neutral", "ziwei_mood_good", "ziwei_mood_bad", "ziwei_mood_wait")


def _mood_labels() -> List[str]:
    return [t(k) for k in _MOOD_OPTIONS]


def _render_cell(palace_key: str) -> None:
    short = t(f"palace_short_{palace_key}")
    st.markdown(
        f"<div style='text-align:center;font-size:0.7rem;font-weight:600;line-height:1.15;"
        f"margin-bottom:2px;'>{short}</div>",
        unsafe_allow_html=True,
    )
    st.selectbox(
        t("ziwei_palace_mood", palace=short),
        _mood_labels(),
        index=0,
        key=f"ziwei_palace_{palace_key}",
        label_visibility="collapsed",
    )


def render_ziwei_section() -> None:
    st.sidebar.subheader(t("ziwei_header"))
    with st.sidebar.expander(t("ziwei_how_expander"), expanded=False):
        st.markdown(t("ziwei_how_body"))

    st.sidebar.caption(t("ziwei_face_caption"))

    for row in _PALACE_FACE:
        width = len(row)
        cols = st.sidebar.columns(width)
        for col, cell in zip(cols, row):
            with col:
                if cell is None:
                    st.empty()
                elif cell == "CENTER":
                    st.markdown(
                        f"<div style='text-align:center;font-size:0.72rem;padding:6px 2px;"
                        f"border:1px dashed #888;border-radius:6px;'>{t('ziwei_center_label')}</div>",
                        unsafe_allow_html=True,
                    )
                    st.text_input(
                        t("ziwei_center_help"),
                        key="ziwei_liuri_note",
                        placeholder=t("ziwei_center_placeholder"),
                        label_visibility="collapsed",
                    )
                else:
                    _render_cell(cell)

    st.sidebar.text_area(
        t("ziwei_help"),
        height=72,
        placeholder=t("ziwei_placeholder"),
        key="ziwei_notes",
    )
    st.sidebar.caption(t("ziwei_disclaimer"))