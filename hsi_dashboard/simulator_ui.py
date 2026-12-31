"""Member-only simulator / backtest tab.

The public dashboard stays login-free.  This tab is the gated feature:
``account_ui.current_email()`` decides whether to render the workspace or a
sign-in prompt, so a guest cannot reach the rulesets or the backtest engine.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from hsi_dashboard import (
    account_ui, daily_forecast, forecast_backtest, flow_snapshot, futu_snapshot,
    hkex_daily, master_forecast, master_view, param_search, sim_engine, sim_rules,
)
from hsi_dashboard.i18n import t

_SS_RESULT = "sim_last_result"
_SS_WALK = "sim_last_walk"
_SS_MSG = "sim_last_message"
_PS_KEY = "ps_last_result"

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
        value=int(base["capital"]), step=5000, key="sim_capital_w",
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


def _pct(v: Optional[float], digits: int = 0) -> str:
    return "—" if v is None else f"{v:.{digits}%}"


def render_param_search(rules: Dict[str, Any], days: List[str]) -> None:
    """Walk-forward coarse grid search; research only, never applies a result."""
    with st.expander(t("ps_title"), expanded=False):
        st.caption(t("ps_hint"))
        dims = st.multiselect(
            t("ps_dims"), list(param_search.SEARCH_DIMS),
            default=list(param_search.DEFAULT_DIMS),
            format_func=lambda v: t("ps_dim_" + v), key="ps_dims_sel",
        )
        folds = st.slider(t("ps_folds"), 1, 3, 1, key="ps_folds_sel")
        st.caption(t("ps_folds_hint"))
        splits = param_search.split_days(days, folds=folds)
        if not splits:
            st.caption(t("ps_insufficient"))
            return
        st.caption(t("ps_split_info", folds=len(splits),
                     train=min(s["train_days"] for s in splits),
                     val=min(s["val_days"] for s in splits)))
        if not param_search.grid(dims):
            return
        allowed = account_ui.can_consume()
        if st.button(t("ps_run"), key="ps_run_btn", disabled=not allowed) \
                and account_ui.charge("backtest"):
            ok = False
            with st.spinner(t("ps_running")):
                try:
                    conn = hkex_daily.connect()
                    try:
                        def _runner(r, a, b):
                            return sim_engine.run_backtest(r, a, b, conn=conn).metrics
                        res = param_search.run_search(
                            rules, days, runner=_runner, folds=folds, dims=dims)
                    finally:
                        conn.close()
                    st.session_state[_PS_KEY] = res
                    ok = res.get("status") == "ok"
                except Exception as exc:  # noqa: BLE001
                    st.session_state[_PS_KEY] = {
                        "status": "error",
                        "note": t("ps_error", err=f"{type(exc).__name__}: {exc}"),
                    }
            # A failed search must not burn one of the free user's credits.
            if ok:
                account_ui.bump("backtest")
            else:
                account_ui.refund("backtest")
        res = st.session_state.get(_PS_KEY)
        if not res:
            return
        if res.get("status") != "ok":
            st.caption(res.get("note") or t("ps_insufficient"))
            return
        st.markdown(f"**{t('ps_result_title')}**")
        best, pl, stb = res["best"] or {}, res["plateau"] or {}, res["stability"] or {}
        c = st.columns(4)
        c[0].metric(t("ps_best"), ", ".join(
            f"{k}={v}" for k, v in (best.get("params") or {}).items()) or "—")
        c[1].metric(t("ps_plateau_size"), f"{pl.get('size', 0)}/{pl.get('total', 0)}")
        c[2].metric(t("ps_val_mean"), "—" if stb.get("val_mean") is None
                    else f"{stb['val_mean']:.3f}")
        c[3].metric(t("ps_gap"), "—" if stb.get("train_val_gap") is None
                    else f"{stb['train_val_gap']:.3f}")
        c = st.columns(4)
        c[0].metric(t("ps_combos"), len(res.get("ranked") or []))
        c[1].metric(t("ps_calls"), int(res.get("runner_calls") or 0))
        c[2].metric(t("ps_val_worst"), "—" if stb.get("val_worst") is None
                    else f"{stb['val_worst']:.3f}")
        c[3].metric(t("ps_plateau"), pl.get("verdict") or "—")
        st.caption(t("ps_verdict_plateau") if pl.get("verdict") == "plateau"
                   else t("ps_verdict_spike"))
        if stb.get("overfit_flag"):
            st.warning(t("ps_overfit"))
        if stb.get("val_count") and not stb.get("val_positive"):
            st.warning(t("ps_all_negative"))
        frame = pd.DataFrame(param_search.result_frame(res))
        st.markdown(f"**{t('ps_table_title')}**")
        st.dataframe(frame.rename(columns={
            "rank": t("ps_col_rank"), "train_score": t("ps_col_train"),
            "val_score": t("ps_col_val"), "in_plateau": t("ps_col_in_plateau"),
        }), use_container_width=True, height=260)
        st.download_button(t("ps_csv"), data="\ufeff" + frame.to_csv(index=False),
                           file_name="hsi_param_search.csv", mime="text/csv")
        st.caption(t("ps_note"))


def render_forecast_backtest() -> None:
    """Walk-forward replay of the point-in-time forecast log, inside 回測."""
    with st.expander(t("fbt_title"), expanded=False):
        st.caption(t("fbt_hint"))
        try:
            conn = daily_forecast.connect()
            raw = forecast_backtest.settled_rows(conn, 250)
            conn.close()
            rows = forecast_backtest.add_flow_features(raw)
        except Exception as exc:  # noqa: BLE001 - DB may be read-only
            rows = []
            st.caption(f"{t('fbt_empty')} ({exc})")
        if not rows:
            st.caption(t("fbt_empty"))
            return

        # Row 1: pre-declared filters, no free threshold fitting.
        c = st.columns(4)
        window = c[0].selectbox(t("fbt_window"), [20, 60, 120], index=1,
                                key="fbt_window_sel")
        flow = c[1].selectbox(t("fbt_flow"), ["all", "a", "b", "balanced"],
                              format_func=lambda v: t("fbt_flow_" + v),
                              key="fbt_flow_sel")
        xs = c[2].selectbox(t("fbt_x"), ["all", "heavy", "light"],
                            format_func=lambda v: t("fbt_x_" + v),
                            key="fbt_x_sel")
        change = c[3].selectbox(t("fbt_change"), ["all", "up", "down", "flat"],
                                format_func=lambda v: t("fbt_change_" + v),
                                key="fbt_change_sel")
        view = rows[-int(window):]
        view = forecast_backtest.filter_rows(view, flow=flow, x=xs, change=change)
        res = forecast_backtest.replay(view)
        if not res["samples"]:
            st.caption(t("fbt_filter_empty"))
            view = rows[-int(window):]
            res = forecast_backtest.replay(view)

        # Row 2: in-sample parameter sandbox. Frozen T-1 features only.
        with st.expander(t("fbt_params_title"), expanded=False):
            st.caption(t("fbt_params_hint"))
            p = st.columns(4)
            w_a = p[0].number_input(t("fbt_w_a"), 0.0, 3.0, 1.0, 0.1,
                                    key="fbt_w_a")
            w_b = p[1].number_input(t("fbt_w_b"), 0.0, 3.0, 1.0, 0.1,
                                    key="fbt_w_b")
            w_x = p[2].number_input(t("fbt_w_x"), 0.0, 3.0, 1.0, 0.1,
                                    key="fbt_w_x")
            delta_gain = p[3].number_input(t("fbt_delta_gain"), -2.0, 2.0, 0.0, 0.1,
                                           key="fbt_delta_gain")
            p = st.columns(3)
            dir_eps = p[0].number_input(t("fbt_dir_eps"), 0.0, 0.5, 0.08, 0.01,
                                        key="fbt_dir_eps")
            drift_k = p[1].number_input(t("fbt_drift_k"), 0.0, 1.0, 0.25, 0.05,
                                        key="fbt_drift_k")
            range_scale = p[2].number_input(t("fbt_range_scale"), 0.5, 2.0, 1.0, 0.1,
                                            key="fbt_range_scale")
            cf = forecast_backtest.replay(forecast_backtest.counterfactual_rows(
                view, w_a=w_a, w_b=w_b, w_x=w_x, delta_gain=delta_gain,
                dir_eps=dir_eps, drift_k=drift_k, range_scale=range_scale))
            cmp = pd.DataFrame([
                {"item": t("fbt_baseline"), "dir_hit": _pct(res["dir_hit_rate"]),
                 "range_cover": _pct(res["avg_range_cover"]),
                 "mae": _pct(res["mae_close"], 2),
                 "strategy": "—" if res["strategy_return_pct"] is None
                             else f"{res['strategy_return_pct']:+.2f}%"},
                {"item": t("fbt_counterfactual"), "dir_hit": _pct(cf["dir_hit_rate"]),
                 "range_cover": _pct(cf["avg_range_cover"]),
                 "mae": _pct(cf["mae_close"], 2),
                 "strategy": "—" if cf["strategy_return_pct"] is None
                             else f"{cf['strategy_return_pct']:+.2f}%"},
            ]).rename(columns={
                "item": t("fbt_compare_item"), "dir_hit": t("fbt_dir_hit"),
                "range_cover": t("fbt_range_cover"), "mae": t("fbt_mae"),
                "strategy": t("fbt_strategy"),
            })
            st.dataframe(cmp, use_container_width=True, hide_index=True)
            st.caption(t("fbt_params_note"))

        c = st.columns(4)
        c[0].metric(t("fbt_samples"), int(res["samples"]))
        c[1].metric(t("fbt_dir_hit"), _pct(res["dir_hit_rate"]))
        c[2].metric(t("fbt_range_cover"), _pct(res["avg_range_cover"]))
        c[3].metric(t("fbt_mae"), _pct(res["mae_close"], 2))
        c = st.columns(4)
        c[0].metric(t("fbt_strategy"),
                    "—" if res["strategy_return_pct"] is None
                    else f"{res['strategy_return_pct']:+.2f}%")
        c[1].metric(t("fbt_benchmark"),
                    "—" if res["benchmark_return_pct"] is None
                    else f"{res['benchmark_return_pct']:+.2f}%")
        c[2].metric(t("fbt_win_rate"), _pct(res["win_rate"]))
        c[3].metric(t("fbt_max_dd"),
                    "—" if res["max_drawdown_pct"] is None
                    else f"{res['max_drawdown_pct']:.2f}%")
        df = pd.DataFrame(res["per_day"])
        st.markdown(f"**{t('fbt_chart_title')}**")
        st.line_chart(df.set_index("d")[["equity", "benchmark"]], height=250)
        st.caption(t("fbt_chart_caption", strategy=t("fbt_strategy_line"),
                     benchmark=t("fbt_benchmark_line")))

        dim = st.selectbox(t("fbt_group_dim"),
                           ["flow_state", "x_state", "change_state"],
                           format_func=lambda v: t("fbt_dim_" + v),
                           key="fbt_group_dim_sel")
        groups = forecast_backtest.group_summary(view, dim)
        st.markdown(f"**{t('fbt_group_title')}**")
        st.dataframe(pd.DataFrame(groups).rename(columns={
            "group": t("fbt_group"), "days": t("fbt_samples"),
            "dir_hit": t("fbt_dir_hit"), "avg_range_cover": t("fbt_range_cover"),
            "mae_close": t("fbt_mae"), "strategy_pct": t("fbt_strategy"),
            "sample_ok": t("fbt_group_ok"),
        }), use_container_width=True, hide_index=True)
        st.caption(t("fbt_group_note"))

        st.markdown(f"**{t('fbt_table_title')}**")
        cols = ["d", "model", "pred_dir", "flow_a", "flow_b", "flow_x",
                "bias", "x_share", "d_bias", "anchor", "pred_low", "pred_high",
                "actual_close", "pnl_pct", "equity", "benchmark", "dir_hit",
                "range_cover"]
        st.dataframe(df[cols], use_container_width=True, height=260)
        st.download_button(
            t("fbt_csv"), data=df[cols].to_csv(index=False).encode("utf-8-sig"),
            file_name="hsi_forecast_backtest.csv", mime="text/csv",
        )
        if not res["sample_ok"]:
            st.caption(t("fbt_small_sample", n=int(res["samples"]),
                         need=int(res["min_samples"])))
        st.caption(t("fbt_note"))


def render_pattern_backtest(email: str) -> None:
    """Settable 'fixed moves' parameter, scored on archived daily calls only.

    The 300+ day HKEX chain has no per-day move labels, so this deliberately
    does NOT feed tags into sim_engine / param_search (that would be
    look-ahead).  It shares the exact controls and scoring with the archive
    comparison panel; read-only, same-period, no orders.
    """
    with st.expander(t("fbt_tag_title"), expanded=False):
        st.caption(t("fbt_tag_hint"))
        tags, tag_mode = master_view.render_pattern_controls(key_prefix="bt")
        try:
            conn = master_forecast.connect()
            cmp = master_forecast.compare(conn, source=None, owner=email,
                                          tags=tags, tag_mode=tag_mode)
            conn.close()
        except Exception as exc:  # noqa: BLE001
            st.caption(f"{t('fbt_empty')} ({exc})")
            return
        if not cmp.get("overlap"):
            st.caption(t("fbt_tag_empty"))
            return
        m = cmp.get("master") or {}
        c = st.columns(4)
        c[0].metric(t("fbt_tag_days"), int(cmp["overlap"]))
        c[1].metric(t("fbt_tag_hit"), _pct(m.get("hit_rate")))
        c[2].metric(t("fbt_tag_cover"), _pct(m.get("avg_cover")))
        c[3].metric(t("fbt_tag_width"), "—" if m.get("avg_width") is None
                    else f"{float(m['avg_width']):,.0f}")
        master_view.render_pattern_breakdown(cmp)
        st.caption(t("fbt_tag_note", proxies=int(cmp.get("proxies", 0))))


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
    # Collapsed by default, and rendered before any early return so the
    # forecast replay stays available even while option-chain history loads.
    render_forecast_backtest()
    render_pattern_backtest(email)
    active = _render_ruleset_bar(email)
    base = _current_rules(email)
    rules = render_rules_editor(email, active, base)
    days = _trading_days()
    if not days:
        st.caption(t("sim_data_empty"))
        return
    start, end, windows = _render_window(days)
    render_param_search(rules, days)
    # Charging still happens on each run, but no quota copy is shown here.
    allowed = account_ui.can_consume()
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
