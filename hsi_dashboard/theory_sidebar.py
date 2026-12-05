from __future__ import annotations

import streamlit as st

from hsi_dashboard.i18n import t


def render_theory_sidebar() -> None:
    with st.sidebar.expander(t("theory_expander"), expanded=False):
        st.markdown(t("theory_body"))