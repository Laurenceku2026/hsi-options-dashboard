"""Member-only simulator / backtest tab.

The public dashboard stays login-free.  This tab is the gated feature:
``account_ui.current_email()`` decides whether to render the workspace or a
sign-in prompt, so a guest cannot reach the rulesets or the backtest engine.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from hsi_dashboard import account_ui, flow_snapshot, futu_snapshot, hkex_daily, sim_engine, sim_rules
from hsi_dashboard.i18n import t

_SS_RESULT = "sim_last_result"
_SS_WALK = "sim_last_walk"
_SS_MSG = "sim_last_message"

_EXPIRY_LABELS = {"near": "sim_exp_near", "next": "sim_exp_next", "quarter": "sim_exp_quarter"}
_SIGNAL_LABELS = {
    "oi_change": "sim_sig_oi_change", "volume_surge": "sim_sig_volume_surge",
    "wall_break": "sim_sig_wall_break", "always": "sim_sig_always",
}
_STRUCTURE_LABELS = {s: f"sim_struct_{s}" for s in sim_rules.STRUCTURES}


def is_member() -> bool:
    return bool(account_ui.current_email())


def _trading_days() -> List[str]:
    try:
        conn = hkex_daily.connect()
        try:
            return sim_engine.trading_days(conn)
        finally:
            conn.close()
    except Exception:
        return []


def _current_rules(email: str) -> Dict[str, Any]:
    items = sim_rules.list_rulesets(email)
    if not items:
        return sim_rules.normalize_rules(None)
    name = st.session_state.get("sim_active_name", items[0]["name"])
    item = next((x for x in items if x["name"] == name), items[0])
    return item["rules"]


def _render_ruleset_bar(email: str) -> Optional[str]:
    st.markdown(f"**{t('sim_rules_title')}**")
    items = sim_rules.list_rulesets(email)
    names = [x["name"] for x in items]
    if not names:
        st.caption(t("sim_rules_none"))
        a, b = st.columns([2, 1])
        with a:
            new_name = st.text_input(t("sim_rules_new_name"), value="my-rules", key="sim_new_name")
        with b:
            if st.button(t("sim_rules_new"), key="sim_new_btn"):
                sim_rules.save_ruleset(email, new_name or "my-rules", sim_rules.normalize_rules(None))
                st.session_state["sim_active_name"] = new_name or "my-rules"
                st.rerun()
        r, c = st.columns([3, 1])
        with r:
            preset = st.selectbox(t("sim_rules_preset"), list(sim_rules.presets()), key="sim_preset_sel")
        with c:
            if st.button(t("sim_rules_apply"), key="sim_preset_btn"):
                sim_rules.save_ruleset(email, preset, sim_rules.presets()[preset])
                st.session_state["sim_active_name"] = preset
                st.rerun()
        return None

    active = st.selectbox(t("sim_rules_select"), names, key="sim_active_name")
    c1, c2, c3 = st.columns([1, 1, 4])
    with c1:
        if st.button(t("sim_rules_copy"), key="sim_copy_btn"):
            sim_rules.copy_ruleset(email, active, f"{active}-copy")
            st.session_state["sim_active_name"] = f"{active}-copy"
            st.rerun()
    with c2:
        if st.button(t("sim_rules_delete"), key="sim_del_btn"):
            sim_rules.delete_ruleset(email, active)
            st.session_state.pop("sim_active_name", None)
            st.rerun()
    return str(active)


def _widget_rules(base: Dict[str, Any]) -> Dict[str, Any]:
    """Render the grouped editor and return the rules dict from widget state."""
    r: Dict[str, Any] = {"capital": st.number_input(
        t("sim_capital"), min_value=10000, max_value=1000000000,
        value=int(base["capital"]), step=50000, key="sim_capital_w",
    )}
    s, e, o, x, c, k, ses = (
        base["selection"], base["entry"], base["order"], base["exit"],
        base["cost"], base["risk"], base["session"],
    )

    with st.expander(t("sim_group_selection")):
        r["selection"] = {
            "expiries": st.multiselect(
                t("sim_field_expiries"), list(sim_rules.EXPIRY_CHOICES), default=s["expiries"],
                format_func=lambda v: t(_EXPIRY_LABELS[v]), key="sim_expiries_w",
            ),
            "strikes_around_atm": st.number_input(t("sim_field_strikes_around_atm"), 0, 20, int(s["strikes_around_atm"]), key="sim_window_w"),
            "min_oi": st.number_input(t("sim_field_min_oi"), 0, 1000000, int(s["min_oi"]), key="sim_minoi_w"),
            "min_volume": st.number_input(t("sim_field_min_volume"), 0, 1000000, int(s["min_volume"]), key="sim_minvol_w"),
            "min_premium": st.number_input(t("sim_field_min_premium"), 0, 10000, int(s["min_premium"]), key="sim_minprem_w"),
            "max_days_to_expiry": st.number_input(t("sim_field_max_days_to_expiry"), 5, 400, int(s["max_days_to_expiry"]), key="sim_maxdte_w"),
            "exit_before_expiry_days": st.number_input(t("sim_field_exit_before_expiry_days"), 0, 30, int(s["exit_before_expiry_days"]), key="sim_exitdte_w"),
        }

    with st.expander(t("sim_group_entry")):
        r["entry"] = {
            "signals": st.multiselect(
                t("sim_field_signals"), list(sim_rules.SIGNALS), default=e["signals"],
                format_func=lambda v: t(_SIGNAL_LABELS[v]), key="sim_signals_w",
            ),
            "signal_mode": st.selectbox(
                t("sim_field_signal_mode"), ["any", "all"],
                index=0 if e["signal_mode"] == "any" else 1,
                format_func=lambda v: t("sim_mode_any" if v == "any" else "sim_mode_all"),
                key="sim_sigmode_w",
            ),
            "oi_change_min": st.number_input(t("sim_field_oi_change_min"), 0, 100000, int(e["oi_change_min"]), key="sim_oichg_w"),
            "volume_surge_multiple": st.number_input(t("sim_field_volume_surge_multiple"), 1.0, 20.0, float(e["volume_surge_multiple"]), key="sim_volmult_w"),
            "wall_break_points": st.number_input(t("sim_field_wall_break_points"), 0, 3000, int(e["wall_break_points"]), key="sim_wall_w"),
            "direction": st.selectbox(
                t("sim_field_direction"), list(sim_rules.DIRECTIONS),
                index=list(sim_rules.DIRECTIONS).index(e["direction"]),
                format_func=lambda v: t(f"sim_dir_{v}"), key="sim_dir_w",
            ),
            "momentum_lookback": st.number_input(t("sim_field_momentum_lookback"), 1, 20, int(e["momentum_lookback"]), key="sim_lookback_w"),
            "cooldown_days": st.number_input(t("sim_field_cooldown_days"), 0, 60, int(e["cooldown_days"]), key="sim_cooldown_w"),
            "max_entries_per_day": st.number_input(t("sim_field_max_entries_per_day"), 1, 10, int(e["max_entries_per_day"]), key="sim_maxentry_w"),
        }

    with st.expander(t("sim_group_order")):
        r["order"] = {
            "structure": st.selectbox(
                t("sim_field_structure"), list(sim_rules.STRUCTURES),
                index=list(sim_rules.STRUCTURES).index(o["structure"]),
                format_func=lambda v: t(_STRUCTURE_LABELS[v]), key="sim_struct_w",
            ),
            "lots": st.number_input(t("sim_field_lots"), 1, 100, int(o["lots"]), key="sim_lots_w"),
            "spread_width_strikes": st.number_input(t("sim_field_spread_width_strikes"), 1, 10, int(o["spread_width_strikes"]), key="sim_width_w"),
            "strike_offset": st.number_input(t("sim_field_strike_offset"), -10, 10, int(o["strike_offset"]), key="sim_offset_w"),
        }

    with st.expander(t("sim_group_exit")):
        r["exit"] = {
            "take_profit_pct": st.number_input(t("sim_field_take_profit_pct"), 1, 1000, int(x["take_profit_pct"]), key="sim_tp_w"),
            "stop_loss_pct": st.number_input(t("sim_field_stop_loss_pct"), 1, 100, int(x["stop_loss_pct"]), key="sim_sl_w"),
            "max_hold_days": st.number_input(t("sim_field_max_hold_days"), 1, 250, int(x["max_hold_days"]), key="sim_hold_w"),
        }

    with st.expander(t("sim_group_cost")):
        st.caption(t("sim_field_exchange_fee") + f" = {sim_engine.EXCHANGE_FEE_PER_SIDE}")
        r["cost"] = {
            "commission_per_side": st.number_input(t("sim_field_commission_per_side"), 0, 1000, int(c["commission_per_side"]), key="sim_comm_w"),
            "exchange_fee_per_side": sim_engine.EXCHANGE_FEE_PER_SIDE,
            "slippage_ticks": st.number_input(t("sim_field_slippage_ticks"), 0, 20, int(c["slippage_ticks"]), key="sim_slip_w"),
            "spread_points": st.number_input(t("sim_field_spread_points"), 0, 200, int(c["spread_points"]), key="sim_spread_w"),
            "fill": st.selectbox(
                t("sim_field_fill"), list(sim_rules.FILL_MODES),
                index=list(sim_rules.FILL_MODES).index(c["fill"]),
                format_func=lambda v: t(f"sim_fill_{v}"), key="sim_fill_w",
            ),
        }

    with st.expander(t("sim_group_risk")):
        r["risk"] = {
            "max_positions": st.number_input(t("sim_field_max_positions"), 1, 50, int(k["max_positions"]), key="sim_maxpos_w"),
            "max_premium_pct": st.number_input(t("sim_field_max_premium_pct"), 1, 100, int(k["max_premium_pct"]), key="sim_maxprem_w"),
            "max_margin_pct": st.number_input(t("sim_field_max_margin_pct"), 1, 100, int(k["max_margin_pct"]), key="sim_maxmargin_w"),
            "daily_loss_limit": st.number_input(t("sim_field_daily_loss_limit"), 0, 1000000000, int(k["daily_loss_limit"]), key="sim_dailyloss_w"),
        }

    with st.expander(t("sim_group_session")):
        r["session"] = {
            "entry_on_expiry_week": st.checkbox(
                t("sim_field_entry_on_expiry_week"), bool(ses["entry_on_expiry_week"]), key="sim_expweek_w"
            ),
        }
    return sim_rules.normalize_rules(r)


def render_rules_editor(email: str, active: Optional[str], base: Dict[str, Any]) -> Dict[str, Any]:
    """Public editor, reused by the live simulator so both pages share widget state."""
    st.markdown(f"**{t('sim_editor_title')}**")
    st.caption(t("sim_editor_hint"))
    rules = _widget_rules(base)
    if st.button(t("sim_rules_save"), key="sim_save_btn"):
        name = active or (st.session_state.get("sim_new_name") or "my-rules")
        sim_rules.save_ruleset(email, name, rules)
        st.session_state["sim_active_name"] = name
        st.session_state[_SS_MSG] = t("sim_rules_saved", name=name)
    msg = st.session_state.pop(_SS_MSG, "")
    if msg:
        st.success(msg)
    return rules


def _render_window(days: List[str]) -> tuple:
    st.markdown(f"**{t('sim_window_title')}**")
    st.caption(t("sim_window_hint"))
    presets = [t("sim_range_all"), t("sim_range_3m"), t("sim_range_6m"), t("sim_range_1y"), t("sim_range_custom")]
    preset = st.radio(t("sim_range_preset"), presets, horizontal=True, key="sim_preset_range")
    if preset == presets[0] or preset == presets[3]:
        start, end = days[0], days[-1]
    elif preset == presets[1]:
        start, end = days[max(0, len(days) - 63)], days[-1]
    elif preset == presets[2]:
        start, end = days[max(0, len(days) - 126)], days[-1]
    else:
        a, b = st.columns(2)
        with a:
            start = st.selectbox(t("sim_start"), days, index=max(0, len(days) - 126), key="sim_start_w")
        with b:
            end = st.selectbox(t("sim_end"), days, index=len(days) - 1, key="sim_end_w")
    walk = st.checkbox(t("sim_walk"), key="sim_walk_cb")
    if walk:
        st.caption(t("sim_walk_hint"))
    windows = st.slider(t("sim_walk_windows"), 2, 6, 3, key="sim_walk_n") if walk else 0
    return start, end, windows


def _render_result(result: sim_engine.BacktestResult) -> None:
    m = result.metrics
    st.markdown(f"**{t('sim_result_title')}**")
    c = st.columns(4)
    vals = [
        ("sim_metric_end_equity", f"{m['end_equity']:,.0f}"),
        ("sim_metric_total_return_pct", f"{m['total_return_pct']:.2f}%"),
        ("sim_metric_annualized_pct", f"{m['annualized_pct']:.2f}%"),
        ("sim_metric_max_drawdown_pct", f"{m['max_drawdown_pct']:.2f}%"),
    ]
    for col, (key, val) in zip(c, vals):
        col.metric(t(key), val)
    c = st.columns(4)
    vals = [
        ("sim_metric_sharpe", f"{m['sharpe']:.2f}"),
        ("sim_metric_trades", str(m["trades"])),
        ("sim_metric_win_rate_pct", f"{m['win_rate_pct']:.1f}%"),
        ("sim_metric_fees_total", f"{m['fees_total']:,.0f}"),
    ]
    for col, (key, val) in zip(c, vals):
        col.metric(t(key), val)
    if result.equity_curve:
        df = pd.DataFrame(result.equity_curve, columns=["day", "equity"])
        df["day"] = pd.to_datetime(df["day"], format="%Y%m%d")
        st.line_chart(df.set_index("day"), height=260)
    if not result.trades:
        st.info(t("sim_no_trades"))
    else:
        st.markdown(f"**{t('sim_trades_title')}**")
        st.dataframe(pd.DataFrame([x.__dict__ for x in result.trades]), use_container_width=True, height=260)
    st.markdown(f"**{t('sim_warn_title')}**")
    for w in result.warnings:
        st.caption(f"• {w}")


def _run_walk(rules: Dict[str, Any], days: List[str], start: str, end: str, windows: int) -> List[Dict[str, Any]]:
    seg = [d for d in days if start <= d <= end]
    if len(seg) < windows * 3:
        return []
    size = len(seg) // windows
    out = []
    for i in range(windows):
        a, b = seg[i * size], seg[min((i + 1) * size - 1, len(seg) - 1)]
        try:
            res = sim_engine.run_backtest(rules, a, b)
            out.append({"window": i + 1, "start": a, "end": b, **res.metrics})
        except sim_engine.EngineError:
            continue
    return out


def _render_data_status() -> None:
    st.markdown(f"**{t('sim_data_title')}**")
    cov = hkex_daily.coverage_readonly()
    if cov["days"]:
        st.caption(t("sim_data_summary", days=cov["days"], rows=f"{cov['rows']:,}",
                     first=cov["first_day"], last=cov["last_day"]))
    else:
        st.caption(t("sim_data_empty"))
    st.markdown(f"**{t('sim_futu_title')}**")
    try:
        fc = futu_snapshot.snapshot_coverage()
    except Exception:
        fc = {"days": 0, "rows": 0, "quoted": 0}
    if fc["days"]:
        st.caption(t("sim_futu_summary", days=fc["days"], rows=f"{fc['rows']:,}", quoted=f"{fc['quoted']:,}"))
    else:
        st.caption(t("sim_futu_empty"))
    try:
        fc2 = flow_snapshot.coverage()
    except Exception:
        fc2 = {"abx_days": 0, "abx_rows": 0, "abx_ticks": 0,
               "bars": 0, "intraday_rows": 0, "first_ts": None, "last_ts": None}
    st.markdown(f"**{t('sim_abx_title')}**")
    if fc2["abx_days"]:
        st.caption(t("sim_abx_summary", days=fc2["abx_days"],
                     rows=f"{fc2['abx_rows']:,}", ticks=f"{fc2['abx_ticks']:,}"))
    else:
        st.caption(t("sim_abx_empty"))
    st.markdown(f"**{t('sim_intraday_title')}**")
    if fc2["bars"]:
        st.caption(t("sim_intraday_summary", bars=fc2["bars"],
                     rows=f"{fc2['intraday_rows']:,}",
                     first=fc2["first_ts"], last=fc2["last_ts"]))
    else:
        st.caption(t("sim_intraday_empty"))


def _render_quota() -> bool:
    """Show the remaining credits and whether another run is allowed."""
    q = account_ui.quota()
    if q["unlimited"]:
        st.caption(t("sim_quota_unlimited"))
    else:
        st.caption(t("sim_quota_left", n=q["remaining"]))
        st.caption(t("sim_charge_note"))
        if not account_ui.can_consume():
            st.warning(t("sim_quota_disabled"))
            return False
    return True


def render_backtest_tab() -> None:
    st.markdown(f"**{t('sim_title')}**")
    email = account_ui.current_email()
    if not email:
        st.info(t("sim_members_only"))
        if st.button(t("sim_login_btn"), key="sim_login_btn"):
            account_ui.open_account_dialog()
        st.caption(t("sim_disclaimer"))
        return

    st.caption(t("sim_signed_in", email=email))
    _render_data_status()
    active = _render_ruleset_bar(email)
    base = _current_rules(email)
    rules = render_rules_editor(email, active, base)
    days = _trading_days()
    if not days:
        st.caption(t("sim_data_empty"))
        return
    start, end, windows = _render_window(days)
    allowed = _render_quota()
    if st.button(t("sim_run"), key="sim_run_btn", disabled=not allowed) and account_ui.charge("backtest"):
        succeeded = False
        with st.spinner(t("sim_running")):
            try:
                result = sim_engine.run_backtest(rules, start, end)
                st.session_state[_SS_RESULT] = result
                sim_rules.record_run(email, active or "unsaved", start, end, result.metrics)
                st.session_state[_SS_WALK] = (
                    _run_walk(rules, days, start, end, windows) if windows else []
                )
                succeeded = True
            except Exception as exc:  # noqa: BLE001
                st.session_state[_SS_RESULT] = None
                st.session_state[_SS_MSG] = t("sim_error", error=f"{type(exc).__name__}: {exc}")
        # A failed run must not burn one of the free user's 30 credits.
        if succeeded:
            account_ui.bump("backtest")
        else:
            account_ui.refund("backtest")
    result = st.session_state.get(_SS_RESULT)
    if result is not None:
        _render_result(result)
    walk_rows = st.session_state.get(_SS_WALK) or []
    if walk_rows:
        st.markdown(f"**{t('sim_walk_title')}**")
        st.dataframe(pd.DataFrame(walk_rows), use_container_width=True)
    st.caption(t("sim_disclaimer"))


# Backwards-compatible name used by older tests / imports.
def render_simulator_tab() -> None:
    render_backtest_tab()
