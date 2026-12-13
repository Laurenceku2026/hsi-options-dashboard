"""Account header, sign-in dialog, plan chooser and quota guard.

Product rule: the whole dashboard stays public. Only three actions consume a
use (manual refresh / Excel export / global AI read), and signing in is asked
for only when the visitor chooses to upgrade. Internal rules are never shown.
"""
from __future__ import annotations

import json
import secrets
from typing import Optional

import streamlit as st
from streamlit.components.v1 import html as components_html

from hsi_dashboard import auth, billing, store, stripe_billing
from hsi_dashboard.i18n import t

_SS_EMAIL = "acct_email"
_SS_GUEST = "acct_guest_id"
_SS_PENDING = "acct_pending_upgrade"
_GUEST_COOKIE = "hsi_guest"
_TOKEN_COOKIE = "hsi_auth"


def _write_guest_cookie(gid: str) -> None:
    try:
        safe = json.dumps(gid)
        js = (
            "<script>(function(){try{var p=window.parent;var s="
            "(p.location.protocol==='https:')?'; Secure':'';"
            f"p.document.cookie='{_GUEST_COOKIE}='+{safe}+'; path=/; max-age=31536000; "
            "SameSite=Lax'+s;}catch(e){}})();</script>"
        )
        components_html(js, height=0, width=0)
    except Exception:
        pass


def guest_id() -> str:
    """Stable anonymous id, tolerant of cookie restrictions."""
    cached = st.session_state.get(_SS_GUEST)
    if cached:
        return str(cached)
    value = ""
    try:
        value = str(st.context.cookies.get(_GUEST_COOKIE) or "")
    except Exception:
        pass
    if not value:
        try:
            value = str(st.query_params.get(_GUEST_COOKIE, "") or "")
        except Exception:
            value = ""
    gid = value or secrets.token_hex(16)
    st.session_state[_SS_GUEST] = gid
    _write_guest_cookie(gid)
    return gid


def current_email() -> Optional[str]:
    cached = st.session_state.get(_SS_EMAIL)
    if cached:
        return str(cached)
    token = auth._token_from_request()
    if not token:
        return None
    email = store.verify_token(token)
    if not email:
        return None
    st.session_state[_SS_EMAIL] = email
    store.merge_guest_usage(guest_id(), email)
    return email


def actor() -> str:
    return store.actor_key(current_email(), guest_id())


def quota() -> dict:
    return store.quota_status(actor())


def can_consume() -> bool:
    q = quota()
    return bool(q["unlimited"]) or (q["remaining"] or 0) > 0


def charge(action_key: str) -> bool:
    """Charge one action. Stable nonce makes Streamlit reruns idempotent."""
    nonce_key = f"quota_nonce::{action_key}"
    if nonce_key not in st.session_state:
        st.session_state[nonce_key] = secrets.token_hex(8)
    a = actor()
    dedupe = f"{a}|{action_key}|{st.session_state[nonce_key]}"
    ok, reason, _status = store.consume(a, action_key, dedupe)
    if not ok:
        if reason == "quota_exhausted":
            st.error(t("acct_quota_end"))
        else:
            st.error(t("acct_error_generic"))
    return ok


def bump(action_key: str) -> None:
    """Allow the next click of the same action to be charged again."""
    st.session_state[f"quota_nonce::{action_key}"] = secrets.token_hex(8)


def _sign_in(email: str) -> None:
    st.session_state[_SS_EMAIL] = email
    token = store.make_token(email)
    try:
        auth._write_cookie(token)
    except Exception:
        pass
    try:
        st.query_params[_TOKEN_COOKIE] = token
    except Exception:
        pass
    store.merge_guest_usage(guest_id(), email)
    if st.session_state.pop(_SS_PENDING, False):
        st.session_state[_SS_PENDING] = True
    st.rerun()


def _render_account_form() -> None:
    st.caption(t("acct_login_required"))
    mode = st.radio(
        t("acct_mode"),
        [t("acct_login_tab"), t("acct_register_tab")],
        key="acct_mode_radio",
        horizontal=True,
    )
    registering = mode == t("acct_register_tab")
    email = st.text_input(t("acct_email"), key="acct_email_input", autocomplete="username")
    password = st.text_input(
        t("acct_password"), type="password", key="acct_password_input",
        autocomplete="current-password" if not registering else "new-password",
    )
    slot = st.empty()
    if registering:
        confirm = st.text_input(
            t("acct_confirm"), type="password", key="acct_confirm_input"
        )
    else:
        confirm = password
    label = t("acct_submit_register") if registering else t("acct_submit_login")
    if st.button(label, type="primary", use_container_width=True, key="acct_submit"):
        email = (email or "").strip().lower()
        if registering and password != confirm:
            slot.error(t("acct_err_mismatch"))
        elif registering:
            ok, reason = store.create_user(email, password)
            if ok:
                _sign_in(email)
            else:
                slot.error(t(f"acct_err_{reason}") if reason in (
                    "bad_email", "short_password", "exists"
                ) else t("acct_error_generic"))
        else:
            ok, reason = store.authenticate(email, password)
            if ok:
                _sign_in(email)
            else:
                slot.error(t("acct_err_invalid") if reason == "invalid" else t("acct_error_generic"))


def _open_account_dialog() -> None:
    @st.dialog(t("acct_dialog_title"))
    def _dlg() -> None:
        _render_account_form()
    _dlg()


def _open_plan_dialog() -> None:
    @st.dialog(t("acct_plan_title"))
    def _dlg() -> None:
        plans = [
            ("monthly", t("acct_plan_monthly")),
            ("quarterly", t("acct_plan_quarterly")),
            ("yearly", t("acct_plan_yearly")),
        ]
        chosen = st.radio(
            t("acct_plan_pick"),
            [p[0] for p in plans],
            format_func=lambda k: dict(plans)[k],
            key="acct_plan_radio",
        )
        if not billing.checkout_ready():
            st.info(t("acct_error_generic"))
            return
        if st.button(t("acct_checkout_cta"), type="primary", use_container_width=True,
                     key="acct_checkout_btn"):
            code, payload = stripe_billing.create_checkout_session(
                current_email() or "", chosen
            )
            url = payload.get("url") if code == 200 else None
            if url:
                st.link_button(t("acct_checkout_open"), url, use_container_width=True)
            else:
                st.error(t("acct_error_generic"))
    _dlg()


def _open_portal_dialog() -> None:
    @st.dialog(t("acct_manage"))
    def _dlg() -> None:
        rec = store.get_account(current_email() or "") or {}
        customer_id = str(rec.get("stripe_customer_id") or "")
        if not customer_id:
            st.info(t("acct_error_generic"))
            return
        code, payload = stripe_billing.create_portal_session(customer_id)
        url = payload.get("url") if code == 200 else None
        if url:
            st.link_button(t("acct_portal_open"), url, use_container_width=True)
        else:
            st.error(t("acct_error_generic"))
    _dlg()


def render_account_header() -> None:
    """Top of the sidebar: identity, remaining uses, upgrade entry."""
    store.init_db()
    email = current_email()
    q = quota()
    st.sidebar.caption(f"{t('acct_user')}: {email or t('acct_guest')}")
    if q["unlimited"]:
        st.sidebar.caption(t("acct_pro"))
    else:
        st.sidebar.caption(t("acct_remaining", n=q["remaining"]))
    if email and q["unlimited"]:
        if st.sidebar.button(t("acct_manage"), key="acct_manage_btn"):
            _open_portal_dialog()
    else:
        if st.sidebar.button(t("acct_upgrade"), key="acct_upgrade_btn"):
            if email:
                _open_plan_dialog()
            else:
                st.session_state[_SS_PENDING] = True
                _open_account_dialog()
    if st.session_state.pop(_SS_PENDING, False) and email:
        _open_plan_dialog()
    st.sidebar.markdown("---")


def render_account_footer() -> None:
    """Bottom of the sidebar: contact and the short AI disclaimer."""
    st.sidebar.markdown("---")
    st.sidebar.caption(t("acct_ai_disclaimer"))
    st.sidebar.caption(t("acct_contact"))
