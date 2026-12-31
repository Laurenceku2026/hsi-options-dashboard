"""Pro-only archive and read-only comparison of externally recorded daily ranges.

Rows are scoped to the signed-in account (``current_email``).  The legacy seed
has ``owner=''`` and is visible to every Pro account as a read-only shared
reference.  An authenticated admin console session can switch to a read-only
all-accounts overview.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from . import account_ui, admin_ui, master_forecast
from .i18n import get_lang, t


def _pct(v) -> str:
    return "—" if v is None else f"{float(v) * 100:.0f}%"


def _current_owner() -> str:
    """Pro accounts are always signed in; fall back to the shared scope."""
    try:
        return str(account_ui.current_email() or master_forecast.PUBLIC_OWNER)
    except Exception:  # noqa: BLE001 - never break the page on an identity read
        return master_forecast.PUBLIC_OWNER


def _is_admin() -> bool:
    try:
        return bool(admin_ui.current_admin())
    except Exception:  # noqa: BLE001
        return False


def _compare_table(cmp: dict) -> pd.DataFrame:
    rows = []
    for key, label in (("master", t("mf_col_master")),
                       ("app_v1", t("mf_col_app")),
                       ("shadow_v2", t("mf_col_shadow"))):
        a = cmp.get(key) or {}
        rows.append({
            t("mf_col_source"): label,
            t("rv_col_samples"): a.get("samples") or 0,
            t("rv_col_hit"): _pct(a.get("hit_rate")),
            t("rv_col_cover"): _pct(a.get("avg_cover")),
            t("rv_col_width"): "—" if a.get("avg_width") is None
                               else f"{float(a['avg_width']):,.0f}",
        })
    return pd.DataFrame(rows)


def _tag_label(tag: str, lang: str) -> str:
    """Chinese/English name plus the storage key, so CSV tags stay recognisable."""
    label = master_forecast.pattern_label(tag, lang)
    return f"{label}（{tag}）" if lang != "en" else f"{label} ({tag})"


def render_pattern_controls(key_prefix: str = "mf") -> tuple:
    """Shared, read-only 'fixed moves' parameter for both comparison panels."""
    lang = get_lang()
    c1, c2 = st.columns([3, 1])
    with c1:
        tags = st.multiselect(t("mf_tag_filter"), list(master_forecast.PATTERNS),
                              format_func=lambda p: _tag_label(p, lang),
                              key=f"{key_prefix}_tag_sel")
    with c2:
        mode = st.selectbox(
            t("mf_tag_mode"), ("any", "all"),
            format_func=lambda v: t("mf_tag_mode_any" if v == "any"
                                    else "mf_tag_mode_all"),
            key=f"{key_prefix}_tag_mode")
    st.caption(t("mf_tag_filter_note"))
    return list(tags), str(mode)


def render_pattern_breakdown(cmp: dict) -> None:
    """Per-move scoreboard, built from the same compare() rows as the table."""
    lang = get_lang()
    stats = master_forecast.pattern_breakdown(cmp)
    st.markdown(f"**{t('mf_tag_breakdown_title')}**")
    if not stats:
        st.caption(t("mf_tag_breakdown_empty"))
        return
    frame = pd.DataFrame([{
        t("mf_pattern_name"): master_forecast.pattern_label(x["tag"], lang),
        t("mf_pattern_tag"): x["tag"],
        t("rv_col_samples"): x["days"],
        t("rv_col_hit"): _pct(x["hit_rate"]),
        t("rv_col_cover"): _pct(x["avg_cover"]),
        t("rv_col_width"): "—" if x["avg_width"] is None
                           else f"{x['avg_width']:,.0f}",
        t("mf_tag_sample_ok"): t("mf_tag_yes") if x["sample_ok"]
                               else t("mf_tag_no"),
    } for x in stats])
    st.dataframe(frame, use_container_width=True, hide_index=True)
    st.caption(t("mf_tag_breakdown_note", n=5))


def _render_entry_form(owner: str) -> None:
    """One-record entry; upserts on (d, source, owner) so a correction is easy.

    The source is an internal storage key, never a user-facing choice: users
    only enter their own daily call and we compare everything in their scope.
    """
    lang = get_lang()
    source = master_forecast.DEFAULT_SOURCE
    st.markdown(f"**{t('mf_form_title')}**")
    st.caption(t("mf_form_note"))
    today = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d")
    with st.form("master_fc_form", clear_on_submit=True):
        c1, c2 = st.columns(2)
        with c1:
            day = st.text_input(t("mf_date"), value=today)
        with c2:
            qualifier = st.selectbox(t("mf_qualifier"),
                                     list(master_forecast.QUALIFIERS))
        c4, c5, c6 = st.columns(3)
        with c4:
            lo = st.number_input(t("mf_lo"), value=0.0, min_value=0.0,
                                 step=50.0, format="%.0f")
        with c5:
            hi = st.number_input(t("mf_hi"), value=0.0, min_value=0.0,
                                 step=50.0, format="%.0f")
        with c6:
            centre = st.number_input(t("mf_centre"), value=0.0, min_value=0.0,
                                     step=50.0, format="%.0f")
        tags = st.multiselect(t("mf_patterns"), list(master_forecast.PATTERNS),
                              format_func=lambda p: _tag_label(p, lang))
        raw = st.text_input(t("mf_raw"), value="")
        note = st.text_input(t("mf_note_input"), value="")
        submitted = st.form_submit_button(t("mf_save"))
    if submitted:
        # An empty range is a "no explicit range" day and never enters hit rates;
        # a filled range must not be labelled 'none'.
        q = "none" if not (lo and hi) else (
            "explicit" if qualifier == "none" else qualifier)
        try:
            master_forecast.add_forecast(
                owner=owner, d=day, source=source, lo=lo, hi=hi, centre=centre,
                qualifier=q, pattern_tags=",".join(tags), raw_text=raw, note=note)
            st.success(t("mf_saved"))
            st.rerun()
        except Exception as exc:  # noqa: BLE001 - surface validation errors
            st.error(f"{t('attr_import_failed')}: {exc}")


def render_master_section() -> None:
    with st.expander(t("mf_title"), expanded=False):
        st.caption(t("mf_caption"))
        owner = _current_owner()
        admin = _is_admin()
        # The admin console is a separate session, not a Pro account.  It may
        # open the overview on its own, but never writes as the shared owner.
        if not account_ui.is_pro() and not admin:
            st.caption(t("rv_pro_only"))
            return
        can_edit = bool(owner)
        all_owners = False
        if admin:
            scope = st.selectbox(t("mf_scope"),
                                 (t("mf_scope_mine"), t("mf_scope_all")), index=0)
            all_owners = scope == t("mf_scope_all")
            st.caption(t("mf_scope_note"))

        try:
            conn = master_forecast.connect()
            rows = master_forecast.list_rows(conn, owner=owner,
                                             all_owners=all_owners, limit=500)
            counts = master_forecast.owner_counts(conn) if all_owners else []
            conn.close()
        except Exception as exc:  # noqa: BLE001 - never crash the page on a broken read
            st.caption(f"{t('rv_empty')} ({exc})")
            return

        # No source selector: users enter their own calls and the comparison
        # covers every row in their account scope.
        # Input is the primary purpose of this panel, so it comes first.
        # Entry / upload / delete are private-scope only; the overview is
        # read-only and the shared seed can never be edited by an account.
        if not all_owners and can_edit:
            st.download_button(t("mf_template"), data=master_forecast.template_csv(),
                               file_name="daily_range_template.csv", mime="text/csv")
            _render_entry_form(owner)
            mine = [r for r in rows if (r.get("owner") or "") == owner and owner]
            if mine:
                with st.form("master_fc_delete"):
                    keys = [f"{r['d']} · {r['source']}" for r in mine]
                    pick = st.selectbox(t("attr_delete_pick"), keys)
                    if st.form_submit_button(t("attr_delete")):
                        r = mine[keys.index(pick)]
                        conn = master_forecast.connect()
                        master_forecast.delete_row(conn, d=r["d"],
                                                   source=r["source"], owner=owner)
                        conn.close()
                        st.success(t("attr_deleted"))
                        st.rerun()
            up = st.file_uploader(t("attr_upload"), type=["csv"],
                                  key="master_fc_upload")
            if up is not None:
                try:
                    parsed = master_forecast.parse_csv(up.read().decode("utf-8-sig"))
                    n = master_forecast.import_rows(parsed, owner=owner)
                    st.success(t("attr_imported", n=n))
                except Exception as exc:  # noqa: BLE001
                    st.error(f"{t('attr_import_failed')}: {exc}")
        elif not can_edit:
            st.caption(t("mf_admin_no_account"))

        tags, tag_mode = render_pattern_controls()
        try:
            conn = master_forecast.connect()
            cmp = master_forecast.compare(conn, source=None, owner=owner,
                                          all_owners=all_owners,
                                          tags=tags, tag_mode=tag_mode)
            conn.close()
        except Exception as exc:  # noqa: BLE001
            st.caption(f"{t('rv_empty')} ({exc})")
            return

        c1, c2, c3 = st.columns(3)
        c1.metric(t("mf_n_ranges"), sum(1 for r in rows if r["lo"] > 0))
        c2.metric(t("mf_overlap"), cmp.get("overlap", 0))
        c3.metric(t("mf_proxies"), cmp.get("proxies", 0))

        if counts:
            st.markdown(f"**{t('mf_owner_stats')}**")
            st.dataframe(pd.DataFrame([{
                t("mf_col_owner"): (t("mf_public") if not x["owner"] else x["owner"]),
                t("mf_n_rows"): x["n"],
                t("mf_n_ranges"): x["ranged"],
            } for x in counts]), use_container_width=True, hide_index=True)

        st.markdown(f"**{t('mf_compare_title')}**")
        st.dataframe(_compare_table(cmp), use_container_width=True, hide_index=True)
        st.caption(t("mf_compare_note", n=cmp.get("min_samples", 10)))
        render_pattern_breakdown(cmp)

        st.markdown(f"**{t('mf_pattern_title')}**")
        st.caption(t("mf_pattern_note"))
        st.dataframe(pd.DataFrame(master_forecast.pattern_glossary(get_lang()))
                     .rename(columns={"tag": t("mf_pattern_tag"),
                                      "label": t("mf_pattern_name"),
                                      "desc": t("mf_pattern_desc")}),
                     use_container_width=True, hide_index=True, height=340)

        st.markdown(f"**{t('mf_saved_list')}** ({len(rows)})")
        if rows:
            # Source is an internal storage key, not part of the on-screen list;
            # the CSV export below still carries the full column set.
            cols = [c for c in master_forecast.CSV_COLUMNS if c != "source"]
            frame = pd.DataFrame(rows)
            if all_owners:
                cols = cols + ["owner"]
                frame["owner"] = frame["owner"].map(
                    lambda v: t("mf_public") if not v else v)
            st.dataframe(frame[cols], use_container_width=True, height=240)
            st.download_button(
                t("mf_export"), data=master_forecast.export_csv(
                    rows, with_owner=all_owners),
                file_name="daily_range.csv", mime="text/csv")
        else:
            st.caption(t("attr_list_empty"))
        st.caption(t("mf_note"))
