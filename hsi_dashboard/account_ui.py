"""Account header, sign-in dialog, plan chooser and quota guard.

Product rule: the whole dashboard stays public. Only three actions consume a
use (manual refresh / Excel export / global AI read), and signing in is asked
for only when the visitor chooses to upgrade. Internal rules are never shown.
"""
from __future__ import annotations

import html as html_lib
import json
import secrets
import time
from datetime import datetime
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

import streamlit as st
from streamlit.components.v1 import html as components_html

from hsi_dashboard import auth, billing, mailer, store, stripe_billing
from hsi_dashboard.i18n import t

_SS_EMAIL = "acct_email"
_SS_GUEST = "acct_guest_id"
_SS_PENDING = "acct_pending_upgrade"
# Set after an explicit sign-out so the still-stale request snapshot
# (st.context.cookies / URL token captured when the page first loaded) cannot
# silently restore the previous session on the next rerun.
_SS_SIGNED_OUT = "acct_signed_out"
_SS_CLEAR_COOKIE_ONCE = "acct_clear_cookie_once"
# Set when a sign-in click saw an empty password while the browser had already
# autofilled the DOM. The next script run finishes the sign-in automatically
# once Streamlit has caught up with the widget value.
_SS_AUTOFILL_RETRY = "acct_autofill_retry"
# The account dialog uses a 3-way radio (login / register / forgot password)
# so switching views never needs st.rerun(), which would close the dialog.
_RESET_PARAM = "reset"
_GUEST_COOKIE = "hsi_guest"
_TOKEN_COOKIE = "hsi_auth"
_ACTIVE_SUB_STATUS = {"active", "trialing"}
_ENDED_SUB_STATUS = {"canceled", "unpaid", "incomplete_expired", "paused"}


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


def _request_header(headers: object, *names: str) -> str:
    """Read a header case-insensitively from ``st.context.headers``."""
    try:
        items = list(headers.items())  # type: ignore[attr-defined]
    except Exception:
        return ""
    for name in names:
        for key, value in items:
            if str(key).lower() == name:
                return str(value).strip()
    return ""


def _origin_from_headers(headers: object) -> str:
    """Pure helper so the origin derivation can be unit-tested."""
    if not headers:
        return ""
    proto = _request_header(
        headers, "x-forwarded-proto", "x-forwarded-protocol"
    ).split(",")[0].strip().lower()
    host = _request_header(headers, "x-forwarded-host", "host").split(",")[0].strip()
    if not host:
        return ""
    if proto not in ("http", "https"):
        proto = "http"
    return f"{proto}://{host}"


def current_app_origin() -> str:
    """Absolute origin of the page the visitor is actually on.

    The Nginx 443 proxy sets X-Forwarded-Proto/Host; direct :8501 access only
    supplies Host. Stripe's success_url is then built on this same origin, so
    returning from payment avoids a fresh DNS/TLS handshake to another host
    and keeps the existing session cookie in scope. The value is validated by
    ``stripe_billing.safe_return_base`` before it reaches Stripe.
    """
    try:
        headers = st.context.headers
    except Exception:
        return ""
    return _origin_from_headers(headers)


def current_email() -> Optional[str]:
    cached = st.session_state.get(_SS_EMAIL)
    if cached:
        return str(cached)
    # After sign-out, ignore the stale cookie/token snapshot of this page load
    # until the visitor signs in again in this session.
    if st.session_state.get(_SS_SIGNED_OUT):
        return None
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


def is_pro() -> bool:
    """True only for a logged-in account on the paid tier."""
    return bool(quota().get("pro"))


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


def refund(action_key: str) -> bool:
    """Roll back the charge for the current click when the action failed."""
    nonce_key = f"quota_nonce::{action_key}"
    nonce = st.session_state.get(nonce_key)
    if not nonce:
        return False
    dedupe = f"{actor()}|{action_key}|{nonce}"
    return store.refund(actor(), dedupe)


def bump(action_key: str) -> None:
    """Allow the next click of the same action to be charged again."""
    st.session_state[f"quota_nonce::{action_key}"] = secrets.token_hex(8)


def _sign_in(email: str, rerun: bool = True, query_param: bool = True) -> None:
    # Single funnel for password login, registration and paid-Checkout auto
    # sign-in: record it once so the admin console can show the last 5 logins.
    # A paid-Checkout return passes rerun=False/query_param=False: this is a
    # fresh script run, so the first render already sees the signed-in state.
    store.record_login(email)
    st.session_state.pop(_SS_SIGNED_OUT, None)
    st.session_state[_SS_EMAIL] = email
    token = store.make_token(email)
    try:
        auth._write_cookie(token)
    except Exception:
        pass
    if query_param:
        try:
            st.query_params[_TOKEN_COOKIE] = token
        except Exception:
            pass
    store.merge_guest_usage(guest_id(), email)
    if st.session_state.pop(_SS_PENDING, False):
        st.session_state[_SS_PENDING] = True
    if rerun:
        st.rerun()


def _sign_out() -> None:
    """Sign out: drop local session, auth cookie, URL token and checkout cache."""
    st.session_state.pop(_SS_EMAIL, None)
    st.session_state.pop(_SS_PENDING, None)
    st.session_state.pop(_CHECKOUT_CACHE, None)
    st.session_state[_SS_SIGNED_OUT] = True
    # The iframe JS that deletes the cookie runs in the browser after this
    # delta is delivered; a rerun would normally replace it before it fires,
    # so ask the next run to render the clear snippet as well.
    st.session_state[_SS_CLEAR_COOKIE_ONCE] = True
    try:
        auth._clear_cookie(_TOKEN_COOKIE)
    except Exception:
        pass
    try:
        if _TOKEN_COOKIE in st.query_params:
            del st.query_params[_TOKEN_COOKIE]
    except Exception:
        pass
    st.rerun()


def _display_name(email: Optional[str]) -> str:
    """Short sidebar name: local part of the email, first letter capitalised."""
    if not email:
        return t("acct_guest")
    local = str(email).split("@", 1)[0].strip()
    return (local[:1].upper() + local[1:]) if local else t("acct_guest")


def _apply_subscription(
    sub: Dict[str, Any], email: str, customer_id: str, fallback_id: str = ""
) -> None:
    """Write tier + subscription row from an already-verified Stripe object."""
    status = str(sub.get("status") or "")
    items = (sub.get("items") or {}).get("data") or []
    price_id = ""
    if items and isinstance(items[0], dict):
        price_id = str((items[0].get("price") or {}).get("id", ""))
    if status in _ACTIVE_SUB_STATUS:
        store.set_pro(email, customer_id, price_id)
    elif status in _ENDED_SUB_STATUS:
        store.set_free(email)
    end = ""
    try:
        raw = sub.get("current_period_end")
        if raw:
            end = datetime.fromtimestamp(int(raw), ZoneInfo("Asia/Hong_Kong")).isoformat()
    except (TypeError, ValueError, OSError):
        pass
    store.upsert_subscription(
        str(sub.get("id") or fallback_id),
        email=email,
        customer_id=customer_id,
        price_id=price_id,
        status=status,
        current_period_end=end,
        metadata_app=str((sub.get("metadata") or {}).get("app", "")),
    )


def _sync_subscription_from_stripe(sub_id: str, email: str, customer_id: str) -> None:
    """Fallback when the Session response has no expanded subscription object.

    Webhook delivery is the primary path, but the Checkout return page can
    verify the session itself instead of waiting for an upstream event.
    """
    if not sub_id:
        return
    code, sub = stripe_billing.retrieve_subscription(sub_id)
    if code != 200 or not isinstance(sub, dict):
        return
    _apply_subscription(sub, email, customer_id, fallback_id=sub_id)


def handle_checkout_return() -> None:
    """Auto sign-in and immediate entitlement after a paid Checkout returns.

    Stripe calls ``/?upgrade=success&session_id={CHECKOUT_SESSION_ID}`` in a
    fresh browser session, so the login cookie may not be present even though
    the customer already registered. Verify the session server-side, then
    issue our own session token and reconcile the subscription right away.

    Speed matters on this path: one expanded API call, a short timeout, and
    no ``st.rerun()`` / URL-token handoff, so the whole Streamlit script runs
    only once before the dashboard is shown.
    """
    try:
        params = st.query_params
        if str(params.get("upgrade") or "") != "success":
            return
        sid = str(params.get("session_id") or "")
    except Exception:
        return
    # One-shot: strip markers before any rerun so the URL stays clean.
    try:
        for key in ("upgrade", "session_id"):
            if key in params:
                del params[key]
    except Exception:
        pass
    dedupe = "checkout_return:" + sid
    if not sid:
        return
    store.init_db()
    if store.event_seen(dedupe):
        return
    code, sess = stripe_billing.retrieve_checkout_session(
        sid, expand_subscription=True, timeout=10
    )
    if code != 200 or not isinstance(sess, dict):
        return
    if str(sess.get("mode") or "") != "subscription":
        return
    if str(sess.get("status") or "") != "complete":
        return
    if str(sess.get("payment_status") or "") not in ("paid", "no_payment_required"):
        return
    if str((sess.get("metadata") or {}).get("app") or "") != "hsi":
        return
    email = str(
        sess.get("customer_email") or sess.get("client_reference_id") or ""
    ).strip().lower()
    if not email:
        return
    customer_id = str(sess.get("customer") or "")
    if not store.get_account(email):
        # Paid without a local account (e.g. registration state lost in the
        # Checkout redirect). Create one with an unguessable password.
        ok, _reason = store.create_user(email, secrets.token_urlsafe(24))
        if not ok:
            return
    if customer_id:
        store.link_customer(email, customer_id)
    sub_payload = sess.get("subscription")
    if isinstance(sub_payload, dict) and sub_payload.get("id"):
        # expand[]=subscription already gave us the verified object: skip the
        # second Stripe round trip entirely.
        _apply_subscription(sub_payload, email, customer_id)
    else:
        _sync_subscription_from_stripe(
            str(sess.get("subscription") or ""), email, customer_id
        )
    store.mark_event_processed(dedupe, "checkout.session.completed")
    _sign_in(email, rerun=False, query_param=False)


def handle_password_reset_return() -> None:
    """Landing handler for ``/?reset=<token>`` from a password-reset email."""
    try:
        token = str(st.query_params.get(_RESET_PARAM) or "").strip()
    except Exception:
        return
    if not token:
        return
    # Strip the one-time token before any rerun so it is not left in the
    # address bar, browser history or a referrer header.
    try:
        if _RESET_PARAM in st.query_params:
            del st.query_params[_RESET_PARAM]
    except Exception:
        pass
    store.init_db()
    _open_reset_password_dialog(token)


def _open_reset_password_dialog(token: str) -> None:
    @st.dialog(t("acct_reset_title"))
    def _dlg() -> None:
        if st.session_state.pop("acct_reset_done", False):
            st.success(t("acct_reset_done"))
            return
        email = store.peek_password_reset(token)
        if not email:
            st.error(t("acct_reset_invalid"))
            return
        st.caption(t("acct_reset_for", email=email))
        new = st.text_input(
            t("acct_reset_new"), type="password",
            key="acct_reset_new", autocomplete="new-password",
        )
        new2 = st.text_input(
            t("acct_reset_confirm"), type="password",
            key="acct_reset_new2", autocomplete="new-password",
        )
        slot = st.empty()
        if st.button(
            t("acct_reset_submit"), type="primary",
            use_container_width=True, key="acct_reset_submit",
        ):
            if new != new2:
                # Password managers silently fill BOTH "new password" fields.
                # The sync bridge can deliver the second one a beat later, so
                # one empty field is a sync race, not an actual mismatch.
                if (not new) != (not new2):
                    slot.warning(t("acct_reset_autofill_hint"))
                else:
                    slot.error(t("acct_change_pw_mismatch"))
                return
            ok, reason = store.redeem_password_reset(token, new or "")
            if not ok:
                key = (
                    "acct_err_short_password" if reason == "short_password"
                    else "acct_reset_invalid" if reason in (
                        "invalid", "used", "expired", "no_user"
                    )
                    else "acct_error_generic"
                )
                slot.error(t(key))
                return
            # The rotated hash invalidates every old session token; issue a
            # fresh one for this browser without touching the URL.
            _sign_in(email, rerun=False, query_param=False)
            st.session_state["acct_reset_done"] = True
            slot.success(t("acct_reset_done"))
    _dlg()


def _render_account_form() -> None:
    mode = st.radio(
        t("acct_mode"),
        [t("acct_login_tab"), t("acct_register_tab"), t("acct_forgot_link")],
        key="acct_mode_radio",
        horizontal=True,
    )
    if mode == t("acct_forgot_link"):
        _render_forgot_form()
        return
    st.caption(t("acct_login_required"))
    registering = mode == t("acct_register_tab")
    email = st.text_input(t("acct_email"), key="acct_email_input", autocomplete="username")
    password = st.text_input(
        t("acct_password"), type="password", key="acct_password_input",
        autocomplete="current-password" if not registering else "new-password",
    )
    slot = st.empty()
    # Browser autofill reaches the DOM before it reaches Streamlit's widget
    # state. A previous click may have set this flag; on this run the widget
    # value has caught up, so complete the sign-in without a second click.
    _retry = st.session_state.pop(_SS_AUTOFILL_RETRY, None)
    _retry_failed = False
    if _retry == "login":
        _pw = str(st.session_state.get("acct_password_input") or "")
        _em = str(st.session_state.get("acct_email_input") or "").strip().lower()
        if _em and _pw:
            ok, _ = store.authenticate(_em, _pw)
            if ok:
                _sign_in(_em)
                return
        elif not _pw:
            _retry_failed = True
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
            elif email and not password:
                # Browser autofill wrote the DOM value without a React change
                # event, so the backend received an empty password. Give the
                # sync bridge one short window to deliver it, then retry once.
                if _retry_failed:
                    slot.warning(t("acct_autofill_hint"))
                else:
                    st.session_state[_SS_AUTOFILL_RETRY] = "login"
                    time.sleep(0.8)
                    st.rerun()
            else:
                slot.error(t("acct_err_invalid") if reason == "invalid" else t("acct_error_generic"))
    elif _retry_failed:
        slot.warning(t("acct_autofill_hint"))


def _render_forgot_form() -> None:
    """Request a one-time reset link. Never reveals whether an email exists."""
    st.caption(t("acct_forgot_hint"))
    email = st.text_input(
        t("acct_email"), key="acct_forgot_email", autocomplete="username"
    )
    slot = st.empty()
    if st.button(
        t("acct_forgot_submit"), type="primary",
        use_container_width=True, key="acct_forgot_submit",
    ):
        email = (email or "").strip().lower()
        token, status = store.request_password_reset(email)
        if status == "bad_email":
            slot.error(t("acct_err_bad_email"))
        elif status == "rate_limited":
            slot.warning(t("acct_forgot_throttled"))
        elif status == "ok" and token:
            url = f"{billing.public_base_url()}/?{_RESET_PARAM}={token}"
            sent, _reason = mailer.send_password_reset_email(
                email, url,
                t("acct_reset_mail_subject"),
                t("acct_reset_mail_body", url=url),
                html=mailer.render_reset_email_html(url),
            )
            if sent:
                slot.success(t("acct_forgot_sent"))
            else:
                # No SMTP configured (or delivery failed): say so plainly and
                # point to the existing support address instead of claiming
                # the email was sent.
                slot.warning(t("acct_forgot_no_mail"))
                st.caption(t("acct_contact"))
        else:
            # no_user / disabled / db_error all get the same neutral reply.
            slot.success(t("acct_forgot_sent"))


def _open_account_dialog() -> None:
    # A fresh dialog always starts on the login tab, even if the last one was
    # closed while the forgot-password view was showing.
    st.session_state.pop("acct_mode_radio", None)

    @st.dialog(t("acct_dialog_title"))
    def _dlg() -> None:
        _render_account_form()
    _dlg()


def open_account_dialog() -> None:
    """Public sign-in entry for member-only features (e.g. the simulator tab)."""
    _open_account_dialog()


def open_upgrade_dialog() -> None:
    """Public Pro upgrade entry for gated features (e.g. the live simulator)."""
    _open_plan_dialog()


_CHECKOUT_CACHE = "acct_checkout_prepared"
_CHECKOUT_TTL_SECONDS = 15 * 60


def _expire_checkout_session() -> None:
    """Forget a delivered Checkout URL; a fresh one is prepared later."""
    st.session_state.pop(_CHECKOUT_CACHE, None)


def _prepare_checkout_session(email: str, plan: str) -> Optional[str]:
    """Return a ready Checkout URL, cached per (email, plan, origin).

    The URL has to exist *before* the CTA is rendered so one click goes
    straight to Stripe. Previously the button only created a Session and then
    showed a second "open checkout" link. A short TTL keeps reruns cheap while
    ensuring a stale (already paid) Session is never reused.
    """
    origin = current_app_origin()
    now = time.time()
    cached = st.session_state.get(_CHECKOUT_CACHE)
    if (
        isinstance(cached, dict)
        and cached.get("email") == email
        and cached.get("plan") == plan
        and cached.get("origin") == origin
        and cached.get("url")
        and now - float(cached.get("ts") or 0) < _CHECKOUT_TTL_SECONDS
    ):
        return str(cached["url"])
    code, payload = stripe_billing.create_checkout_session(
        email, plan, return_to=origin
    )
    url = str(payload.get("url") or "") if code == 200 else ""
    st.session_state[_CHECKOUT_CACHE] = {
        "email": email, "plan": plan, "origin": origin, "url": url, "ts": now,
    }
    return url or None


def _render_checkout_cta(label: str, url: str) -> None:
    """Render a same-tab Checkout anchor.

    ``st.link_button`` always uses target="_blank", so Stripe returns to
    success_url in a *new* tab while the original tab stays on the plan dialog
    showing "前往付款". A plain anchor with target="_self" keeps one browser
    tab for the whole flow: the return reloads this app and
    :func:`handle_checkout_return` signs in and grants Pro immediately.
    """
    st.markdown(
        '<a href="{url}" target="_self" rel="noopener" '
        'style="display:block;box-sizing:border-box;width:100%;margin:0;'
        'padding:0.5rem 0.75rem;border-radius:0.5rem;'
        'background:var(--primary-color,#ff4b4b);color:#fff;'
        'font-weight:600;text-align:center;text-decoration:none;'
        'line-height:1.5;cursor:pointer;">{label}</a>'.format(
            url=html_lib.escape(url, quote=True),
            label=html_lib.escape(label),
        ),
        unsafe_allow_html=True,
    )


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
        url = _prepare_checkout_session(current_email() or "", chosen)
        if url:
            _render_checkout_cta(t("acct_checkout_cta"), url)
            st.caption(t("acct_checkout_hint"))
        else:
            st.error(t("acct_error_generic"))
            if st.button(t("acct_checkout_retry"), key="acct_checkout_retry_btn"):
                _expire_checkout_session()
                st.rerun()
    _dlg()


def _open_portal_dialog() -> None:
    @st.dialog(t("acct_manage"))
    def _dlg() -> None:
        rec = store.get_account(current_email() or "") or {}
        customer_id = str(rec.get("stripe_customer_id") or "")
        if not customer_id:
            st.info(t("acct_error_generic"))
            return
        code, payload = stripe_billing.create_portal_session(
            customer_id, return_to=current_app_origin()
        )
        url = payload.get("url") if code == 200 else None
        if url:
            st.link_button(t("acct_portal_open"), url, use_container_width=True)
        else:
            st.error(t("acct_error_generic"))
    _dlg()


def _open_change_password_dialog() -> None:
    """Self-service password change for a signed-in account.

    Tokens embed a prefix of the password hash, so after rotating the hash we
    issue a fresh token for this browser session; any other device still using
    the old token is signed out automatically.
    """
    @st.dialog(t("acct_change_pw_title"))
    def _dlg() -> None:
        email = current_email()
        if not email:
            st.error(t("acct_error_generic"))
            return
        old = st.text_input(
            t("acct_change_pw_old"), type="password",
            key="acct_pw_old", autocomplete="current-password",
        )
        new = st.text_input(
            t("acct_change_pw_new"), type="password",
            key="acct_pw_new", autocomplete="new-password",
        )
        new2 = st.text_input(
            t("acct_change_pw_confirm"), type="password",
            key="acct_pw_new2", autocomplete="new-password",
        )
        st.caption(t("acct_change_pw_hint"))
        slot = st.empty()
        if st.button(
            t("acct_change_pw_submit"), type="primary",
            use_container_width=True, key="acct_pw_submit",
        ):
            if new != new2:
                slot.error(t("acct_change_pw_mismatch"))
            else:
                ok, reason = store.change_password(email, old, new)
                if not ok:
                    key = (
                        f"acct_err_{reason}"
                        if reason in ("short_password", "wrong_old_password", "no_user")
                        else "acct_error_generic"
                    )
                    slot.error(t(key))
                    return
                token = store.make_token(email)
                try:
                    auth._write_cookie(token)
                except Exception:
                    pass
                try:
                    st.query_params[_TOKEN_COOKIE] = token
                except Exception:
                    pass
                st.session_state[_SS_EMAIL] = email
                st.session_state.pop(_SS_SIGNED_OUT, None)
                slot.success(t("acct_change_pw_done"))
    _dlg()


def render_account_header() -> None:
    """Top of the sidebar: identity, remaining uses, upgrade entry."""
    store.init_db()
    if st.session_state.pop(_SS_CLEAR_COOKIE_ONCE, False):
        try:
            auth._clear_cookie(_TOKEN_COOKIE)
        except Exception:
            pass
    email = current_email()
    q = quota()
    st.sidebar.caption(f"{t('acct_user')}: {_display_name(email)}")

    # Row 1: quota label on the left, the single plan button beside it.
    # Keeping 管理訂閱 / 升級到專業版 next to 「無限次」 frees the row below
    # for just two buttons (登入/登出 + 改密碼) instead of three cramped ones.
    label_col, plan_col = st.sidebar.columns([3, 2])
    with label_col:
        if q["unlimited"]:
            st.caption(t("acct_pro"))
        else:
            st.caption(t("acct_remaining", n=q["remaining"]))
    open_portal = open_plan = open_change_pw = False
    with plan_col:
        if email and q["unlimited"]:
            if st.button(t("acct_manage"), key="acct_manage_btn", use_container_width=True):
                open_portal = True
        else:
            if st.button(t("acct_upgrade"), key="acct_upgrade_btn", use_container_width=True):
                if email:
                    open_plan = True
                else:
                    st.session_state[_SS_PENDING] = True
                    _open_account_dialog()

    # Row 2: auth + password only (guests have no password to change).
    if email:
        auth_col, pw_col = st.sidebar.columns([1, 1])
        with pw_col:
            if st.button(t("acct_change_pw_btn"), key="acct_change_pw_btn", use_container_width=True):
                open_change_pw = True
    else:
        auth_col = st.sidebar.container()
    with auth_col:
        if email:
            if st.button(t("acct_logout_btn"), key="acct_logout_btn", use_container_width=True):
                _sign_out()
        else:
            if st.button(t("acct_login_btn"), key="acct_login_btn", use_container_width=True):
                _open_account_dialog()
    if open_portal:
        _open_portal_dialog()
    if open_plan:
        _open_plan_dialog()
    if open_change_pw:
        _open_change_password_dialog()
    if st.session_state.pop(_SS_PENDING, False) and email:
        _open_plan_dialog()
    st.sidebar.markdown("---")


def render_account_footer() -> None:
    """Bottom of the sidebar: contact and the short AI disclaimer."""
    st.sidebar.markdown("---")
    st.sidebar.caption(t("acct_ai_disclaimer"))
    st.sidebar.caption(t("acct_contact"))
