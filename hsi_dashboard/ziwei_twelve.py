"""Manual Zi Wei twelve-palace tags with data-driven auto suggestions.

The chart face is a fixed sample layout (Life palace at noon); real charts
rotate. Auto suggestions come from deterministic dashboard rules and never
override a palace the user has edited manually.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import streamlit as st

from hsi_dashboard.i18n import palace_new, palace_old, t

RowCell = Union[str, None]
PalaceRow = Sequence[RowCell]

_PALACE_FACE: Tuple[PalaceRow, ...] = (
    ("parents", "ming", "siblings"),
    ("fortune", None, "spouse"),
    ("property", "CENTER", "children"),
    ("career", "friends", "travel", "wealth"),
    (None, None, "health", None, None),
)

_ALL_PALACES = (
    "parents", "ming", "siblings", "fortune", "spouse", "property",
    "children", "career", "friends", "travel", "wealth", "health",
)
_MOOD_OPTIONS = ("ziwei_mood_neutral", "ziwei_mood_good", "ziwei_mood_bad", "ziwei_mood_wait")
_AUTO_KEY = "ziwei_auto_on"
_OVERRIDE_KEY = "ziwei_manual_override"


def _mood_labels() -> List[str]:
    return [t(k) for k in _MOOD_OPTIONS]


def _apply_auto(suggestions: Dict[str, str]) -> None:
    """Button callback: re-apply every data-driven suggestion."""
    st.session_state[_AUTO_KEY] = True
    st.session_state[_OVERRIDE_KEY] = set()
    for palace, label in suggestions.items():
        st.session_state[f"ziwei_palace_{palace}"] = t(label)


def _clear_tags() -> None:
    """Button callback: back to a fully empty manual board."""
    st.session_state[_AUTO_KEY] = False
    st.session_state[_OVERRIDE_KEY] = set(_ALL_PALACES)
    for palace in _ALL_PALACES:
        st.session_state[f"ziwei_palace_{palace}"] = t("ziwei_mood_neutral")


def _mark_manual(palace: str) -> None:
    """Selectbox callback: remember that this palace is user-owned."""
    overrides = set(st.session_state.get(_OVERRIDE_KEY, set()))
    overrides.add(palace)
    st.session_state[_OVERRIDE_KEY] = overrides


def _render_cell(palace_key: str, ctx: Optional[Dict[str, Any]]) -> None:
    new_name = palace_new(palace_key)
    old_name = palace_old(palace_key)
    label_key = f"ziwei_palace_{palace_key}"
    overrides = set(st.session_state.get(_OVERRIDE_KEY, set()))
    if (
        ctx
        and st.session_state.get(_AUTO_KEY, True)
        and palace_key in ctx.get("suggestions", {})
        and palace_key not in overrides
    ):
        st.session_state[label_key] = t(ctx["suggestions"][palace_key])
    # Narrow sidebar column: new name on top, original palace name in small type.
    st.markdown(
        f"<div style='text-align:center;font-size:0.88rem;font-weight:600;line-height:1.2;"
        f"margin-bottom:1px;'>{new_name}</div>"
        f"<div style='text-align:center;font-size:0.66rem;line-height:1.1;"
        f"opacity:0.6;margin-bottom:3px;'>{old_name}</div>",
        unsafe_allow_html=True,
    )
    st.selectbox(
        t("ziwei_palace_mood", palace=new_name),
        _mood_labels(),
        key=label_key,
        on_change=_mark_manual,
        args=(palace_key,),
        label_visibility="collapsed",
    )


def render_ziwei_section(ctx: Optional[Dict[str, Any]] = None) -> None:
    st.sidebar.subheader(t("ziwei_header"))
    with st.sidebar.expander(t("ziwei_how_expander"), expanded=False):
        st.markdown(t("ziwei_how_body"))
        st.caption(t("ziwei_name_hint"))
    st.sidebar.caption(t("ziwei_face_caption"))

    if ctx:
        b1, b2 = st.sidebar.columns(2)
        b1.button(
            t("ziwei_auto_btn"),
            key="ziwei_apply_auto",
            on_click=_apply_auto,
            args=(ctx["suggestions"],),
        )
        b2.button(t("ziwei_clear_btn"), key="ziwei_clear_tags", on_click=_clear_tags)
        st.sidebar.caption(t("ziwei_auto_note"))
        st.sidebar.markdown(f"**{t('ziwei_posture_title')}**")
        st.sidebar.info(t(f"ziwei_posture_{ctx['posture']}"))
        st.sidebar.caption(t("ziwei_posture_note"))

    for row in _PALACE_FACE:
        cols = st.sidebar.columns(len(row))
        for col, cell in zip(cols, row):
            with col:
                if cell is None:
                    st.empty()
                elif cell == "CENTER":
                    st.markdown(
                        f"<div style='text-align:center;font-size:0.9rem;padding:6px 2px;"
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
                    _render_cell(cell, ctx)

    st.sidebar.text_area(
        t("ziwei_help"),
        height=72,
        placeholder=t("ziwei_placeholder"),
        key="ziwei_notes",
    )
    st.sidebar.caption(t("ziwei_disclaimer"))
    if ctx:
        st.sidebar.caption(t("ziwei_auto_disclaimer"))
