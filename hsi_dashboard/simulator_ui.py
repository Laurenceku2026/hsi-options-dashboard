"""Member-only simulator / backtest tab.

The public dashboard stays login-free.  This tab is the first gated feature:
``account_ui.current_email()`` decides whether to render the workspace or a
sign-in prompt, so a guest cannot reach the simulator by any route.
"""
from __future__ import annotations

import streamlit as st

from hsi_dashboard import account_ui, hkex_daily
from hsi_dashboard.i18n import t


def is_member() -> bool:
    return bool(account_ui.current_email())


def render_simulator_tab() -> None:
    st.markdown(f"**{t('sim_title')}**")
    email = account_ui.current_email()
    if not email:
        st.info(t("sim_members_only"))
        if st.button(t("sim_login_btn"), key="sim_login_btn"):
            account_ui.open_account_dialog()
        st.caption(t("sim_disclaimer"))
        return

    st.caption(t("sim_signed_in", email=email))
    st.markdown(f"**{t('sim_data_title')}**")
    cov = hkex_daily.coverage_readonly()
    if cov["days"]:
        st.caption(
            t(
                "sim_data_summary",
                days=cov["days"],
                rows=f"{cov['rows']:,}",
                first=cov["first_day"],
                last=cov["last_day"],
            )
        )
    else:
        st.caption(t("sim_data_empty"))
    st.markdown(f"**{t('sim_window_title')}**")
    st.caption(t("sim_window_hint"))
    st.caption(t("sim_disclaimer"))
