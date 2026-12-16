"""Member-only live simulator page (server-side, continuous execution)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from hsi_dashboard import account_ui, flow_snapshot, paper_engine, sim_rules, simulator_ui
from hsi_dashboard.i18n import t

_SS_MSG = "paper_last_message"


def _coverage() -> None:
    st.markdown(f"**{t('paper_data_title')}**")
    try:
        cov = flow_snapshot.coverage()
    except Exception:
        cov = {"bars": 0, "intraday_rows": 0, "last_ts": None}
    if cov["bars"]:
        st.caption(t("paper_data_summary", bars=cov["bars"],
                    rows=f"{cov['intraday_rows']:,}", last=cov["last_ts"]))
    else:
        st.caption(t("paper_data_empty"))


def _status(sess: Optional[Dict[str, Any]], rules: Dict[str, Any]) -> None:
    capital = float(rules["capital"])
    cols = st.columns(5)
    cols[0].metric(t("paper_col_started"),
                   (sess["started_at"][:16].replace("T", " ") if sess else "—"))
    cols[1].metric(t("paper_col_last"),
                  (sess["last_ts"][8:10] + ":" + sess["last_ts"][10:] if sess and sess["last_ts"] else "—"))
    cols[2].metric(t("paper_col_cash"), f"{(sess['cash'] if sess else capital):,.0f}")
    cols[3].metric(t("paper_col_equity"), f"{(sess['equity'] if sess else capital):,.0f}")
    cols[4].metric(t("paper_col_pnl"),
                   f"{(sess['equity'] - capital if sess else 0):,.0f}")
    state = t("paper_status_running") if sess and sess["status"] == "running" else (
        t("paper_status_stopped") if sess else t("paper_status_none")
    )
    st.caption(f"{t('paper_title')}：{state} · {t('paper_col_positions')}："
               f"{len(paper_engine.positions(sess['id'])) if sess else 0}")


def _positions_table(sid: int) -> None:
    st.markdown(f"**{t('paper_positions_title')}**")
    rows = paper_engine.positions(sid)
    if not rows:
        st.caption(t("paper_empty"))
        return
    df = pd.DataFrame(rows)[
        ["opened_ts", "expiry", "strike", "cp", "qty", "lots", "entry_points", "structure"]
    ]
    df["qty"] = df["qty"].map(lambda v: "L" if int(v) > 0 else "S")
    df = df.rename(columns={
        "opened_ts": t("paper_col_opened"), "expiry": t("paper_col_expiry"),
        "strike": t("paper_col_strike"), "cp": t("paper_col_cp"),
        "qty": t("paper_col_qty"), "lots": t("paper_col_lots"),
        "entry_points": t("paper_col_entry"), "structure": t("paper_col_structure"),
    })
    st.dataframe(df, use_container_width=True, height=220)


def _events_table(sid: int) -> None:
    st.markdown(f"**{t('paper_events_title')}**")
    rows: List[Dict[str, Any]] = paper_engine.events(sid, 100)
    if not rows:
        st.caption(t("paper_empty"))
        return
    df = pd.DataFrame(rows)[["ts", "kind", "detail", "pnl", "equity"]]
    df = df.rename(columns={
        "ts": t("paper_col_time"), "kind": t("paper_col_kind"),
        "detail": t("paper_col_detail"), "pnl": t("paper_col_pnl_col"),
        "equity": t("paper_col_equity_col"),
    })
    st.dataframe(df, use_container_width=True, height=280)


def render_paper_tab() -> None:
    st.markdown(f"**{t('paper_title')}**")
    email = account_ui.current_email()
    if not email:
        st.info(t("paper_members_only"))
        if st.button(t("sim_login_btn"), key="paper_login_btn"):
            account_ui.open_account_dialog()
        st.caption(t("paper_disclaimer"))
        return
    if not account_ui.is_pro():
        st.info(t("paper_pro_only"))
        if st.button(t("acct_upgrade"), key="paper_upgrade_btn"):
            account_ui.open_upgrade_dialog()
        st.caption(t("paper_disclaimer"))
        return

    st.caption(t("sim_signed_in", email=email))
    st.caption(t("paper_hint"))
    _coverage()
    msg = st.session_state.pop(_SS_MSG, "")
    if msg:
        st.success(msg)

    items = sim_rules.list_rulesets(email)
    if not items:
        st.info(t("paper_no_rules"))
        st.caption(t("paper_disclaimer"))
        return
    names = [x["name"] for x in items]
    active = paper_engine.active_session(email)
    # Share the selectbox key with the backtest page: the ruleset chosen there
    # is inherited here, and a change here follows the user back as well.
    if active and active["ruleset_name"] in names:
        st.session_state["sim_active_name"] = active["ruleset_name"]
    chosen = st.selectbox(
        t("paper_ruleset"), names, key="sim_active_name", disabled=bool(active),
    )
    active_name = active["ruleset_name"] if active else str(chosen)
    base = next((x["rules"] for x in items if x["name"] == active_name), items[0]["rules"])

    st.markdown(f"**{t('paper_rules_title')}**")
    st.caption(t("paper_rules_hint"))
    if active:
        st.caption(t("paper_rules_locked", name=active_name))
    # Same widget keys as the backtest editor, so unsaved edits carry over too.
    rules = simulator_ui.render_rules_editor(email, active_name, base)
    _status(active or paper_engine.latest_session(email), rules)

    if active:
        c1, c2, c3 = st.columns([1, 1, 2])
        with c1:
            if st.button(t("paper_stop"), key="paper_stop_btn"):
                paper_engine.stop(email)
                st.session_state[_SS_MSG] = t("paper_stopped")
                st.rerun()
        with c2:
            if st.button(t("paper_reset"), key="paper_reset_btn"):
                paper_engine.reset(email, active_name, rules)
                st.session_state[_SS_MSG] = t("paper_reset_done")
                st.rerun()
        with c3:
            if st.button(t("paper_apply"), key="paper_apply_btn"):
                paper_engine.update_rules(email, rules, active_name)
                st.session_state[_SS_MSG] = t("paper_applied")
                st.rerun()
        sid = int(active["id"])
    else:
        if st.button(t("paper_start"), key="paper_start_btn", type="primary"):
            paper_engine.start(email, active_name, rules)
            st.session_state[_SS_MSG] = t("paper_started")
            st.rerun()
        latest = paper_engine.latest_session(email)
        sid = int(latest["id"]) if latest else 0

    if sid:
        _positions_table(sid)
        _events_table(sid)
    st.caption(t("paper_disclaimer"))
