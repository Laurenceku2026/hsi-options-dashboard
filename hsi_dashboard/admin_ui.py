"""Administrator console: independent sign-in and user management.

Security contract
-----------------
* Admin credentials are NEVER written to source files or Git. They come from
  environment variables (on ECS: a 0600 systemd EnvironmentFile) or from
  Streamlit Secrets for local development. ``HSI_ADMIN_PASSWORD_SHA256`` is
  preferred so even the env file contains no plaintext password.
* The admin session uses its own HMAC-signed cookie (``hsi_admin``), domain
  separated from the ordinary user's ``hsi_auth`` token. It is not an account
  in the public ``users`` table, so it never appears in the managed list and
  never consumes quota.
* The dashboard stays public. Only the top-right gear opens this console.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
import unicodedata
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st

from hsi_dashboard import auth, store
from hsi_dashboard.i18n import t

DEFAULT_PASSWORD = "1234567"

# Chinese IMEs frequently emit ￥ / ¥ / ＄ instead of the ASCII "$" the admin
# actually intended, and chat clients wrap pasted secrets in backticks or add
# zero-width characters. Normalising these makes sign-in forgiving without
# ever storing or logging the plaintext password.
_CURRENCY_TO_DOLLAR = {
    "\u00a5": "$",  # ¥
    "\uffe5": "$",  # ￥
    "\uff04": "$",  # ＄
    "\ufe69": "$",  # ﹩
}
_INVISIBLE = {
    ord("\u200b"): None,  # zero-width space
    ord("\u200c"): None,
    ord("\u200d"): None,
    ord("\u2060"): None,
    ord("\ufeff"): None,  # BOM
    ord("\u00ad"): None,  # soft hyphen
    ord("\r"): None,
    ord("\n"): None,
    ord("\t"): None,
}
_WRAPPERS = "`\"'\u2018\u2019\u201c\u201d"


def _normalize_credential(value: str) -> str:
    """NFKC + IME/copy-paste cleanup. Returns a candidate, never the raw secret."""
    s = unicodedata.normalize("NFKC", value or "")
    s = "".join(_CURRENCY_TO_DOLLAR.get(ch, ch) for ch in s)
    s = s.translate(_INVISIBLE)
    s = s.strip()
    while len(s) >= 2 and s[0] in _WRAPPERS and s[-1] in _WRAPPERS:
        s = s[1:-1].strip()
    return s


def _credential_candidates(value: str) -> List[str]:
    raw = (value or "").strip()
    norm = _normalize_credential(value)
    compact = "".join(norm.split())  # tolerate spaces accidentally pasted inside
    out: List[str] = []
    for candidate in (raw, norm, compact):
        if candidate and candidate not in out:
            out.append(candidate)
    return out


_ADMIN_COOKIE = "hsi_admin"
_ADMIN_TTL = 2 * 60 * 60
_MAX_FAILS = 5
_LOCK_SECONDS = 60

_SS_USER = "hsi_admin_user"
_SS_TOKEN = "hsi_admin_token"
_SS_STAGE = "hsi_admin_stage"
_SS_FAILS = "hsi_admin_fails"
_SS_LOCK = "hsi_admin_lock"
_SS_COOKIE_DONE = "hsi_admin_cookie_done"
_SS_AUTOFILL_RETRY = "hsi_admin_autofill_retry"


# --------------------------------------------------------------------------
# Credentials and signed admin session (no Streamlit state involved)
# --------------------------------------------------------------------------
def _secret(name: str) -> str:
    value = str(os.environ.get(name) or "").strip()
    if value:
        return value
    try:
        return str(st.secrets.get(name, "") or "").strip()
    except Exception:
        return ""


def _admin_user() -> str:
    return _secret("HSI_ADMIN_USER")


def _configured_digests() -> List[str]:
    """One or more SHA-256 digests (comma/whitespace separated)."""
    raw = _secret("HSI_ADMIN_PASSWORD_SHA256")
    if not raw:
        return []
    return [part.strip().lower() for part in re.split(r"[,;\s]+", raw) if part.strip()]


def _password_matches(given: str) -> bool:
    """Compare against digest(s) when configured, else the plaintext secret."""
    digests = _configured_digests()
    candidates = _credential_candidates(given)
    if digests:
        for candidate in candidates:
            got = hashlib.sha256(candidate.encode("utf-8")).hexdigest()
            for digest in digests:
                if hmac.compare_digest(got, digest):
                    return True
        return False
    plain = _secret("HSI_ADMIN_PASSWORD")
    if not plain:
        return False
    plain_norm = _normalize_credential(plain)
    # compare_digest only accepts ASCII *str*; encode to bytes so full-width
    # IME characters never raise TypeError.
    plain_b = plain.encode("utf-8")
    plain_norm_b = plain_norm.encode("utf-8")
    for candidate in candidates:
        candidate_b = candidate.encode("utf-8")
        if hmac.compare_digest(candidate_b, plain_b) or hmac.compare_digest(
            candidate_b, plain_norm_b
        ):
            return True
    return False


def admin_configured() -> bool:
    return bool(_admin_user()) and bool(
        _configured_digests() or _secret("HSI_ADMIN_PASSWORD")
    )


def _log_auth_failure(username: str, password: str, *, user_ok: bool) -> None:
    """Write a *redacted* diagnostic to journald. No plaintext password ever."""
    try:
        raw = (password or "").strip()
        norm = _normalize_credential(password)
        short = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]
        print(
            "[hsi-admin-auth] FAIL user_ok=%s user_len=%d user_repr=%r "
            "pw_len=%d pw_norm_len=%d pw_sha12=%s pw_norm_sha12=%s "
            "normalized=%s candidates=%d"
            % (
                user_ok,
                len(username or ""),
                (username or "")[:40],
                len(raw),
                len(norm),
                short(raw),
                short(norm),
                raw != norm,
                len(_credential_candidates(password)),
            ),
            file=sys.stderr,
            flush=True,
        )
    except Exception:
        pass


def authenticate_admin(username: str, password: str) -> bool:
    expected_user = _admin_user()
    if not expected_user or not admin_configured():
        return False
    expected_norm = _normalize_credential(expected_user).casefold()
    user_ok = any(
        candidate.casefold() == expected_norm
        for candidate in _credential_candidates(username)
    )
    if not user_ok:
        # Constant-ish work for unknown usernames.
        hashlib.pbkdf2_hmac(
            "sha256", (password or "").encode("utf-8"), b"\x00" * 16, 260_000, dklen=32
        )
        _log_auth_failure(username, password, user_ok=False)
        return False
    ok = _password_matches(password)
    if not ok:
        _log_auth_failure(username, password, user_ok=True)
    return ok


def make_admin_token(ttl: int = _ADMIN_TTL) -> str:
    payload = {
        "u": _admin_user(),
        "r": "admin",
        "exp": int(time.time()) + ttl,
        "n": secrets.token_hex(8),
    }
    body = store._b64u_encode(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(
        store.server_secret(), ("admin|" + body).encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{body}.{sig}"


def _verify_admin_token(token: str) -> Optional[str]:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    expected = hmac.new(
        store.server_secret(), ("admin|" + body).encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(store._b64u_decode(body).decode("utf-8"))
        user = str(payload["u"])
        role = str(payload.get("r", ""))
        exp = int(payload["exp"])
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None
    if role != "admin" or exp < int(time.time()):
        return None
    if not hmac.compare_digest(
        user.encode("utf-8"), _admin_user().encode("utf-8")
    ):
        return None
    return user


def _persist_admin_session() -> None:
    """Write the cookie once; fall back to a one-shot URL handoff."""
    if st.session_state.get(_SS_COOKIE_DONE):
        return
    token = str(st.session_state.get(_SS_TOKEN) or "")
    if not token:
        return
    try:
        auth._write_cookie(token, max_age=_ADMIN_TTL, name=_ADMIN_COOKIE)
    except Exception:
        pass
    st.session_state[_SS_COOKIE_DONE] = True
    try:
        if _ADMIN_COOKIE in st.query_params:
            del st.query_params[_ADMIN_COOKIE]
    except Exception:
        pass


def current_admin() -> Optional[str]:
    cached = st.session_state.get(_SS_USER)
    if cached:
        _persist_admin_session()
        return str(cached)
    token = auth._token_from_request(_ADMIN_COOKIE)
    user = _verify_admin_token(token or "")
    if not user:
        return None
    st.session_state[_SS_USER] = user
    st.session_state[_SS_TOKEN] = token
    st.session_state[_SS_COOKIE_DONE] = True
    try:
        if _ADMIN_COOKIE in st.query_params:
            del st.query_params[_ADMIN_COOKIE]
    except Exception:
        pass
    return user


def logout_admin() -> None:
    for key in (
        _SS_USER, _SS_TOKEN, _SS_STAGE, _SS_FAILS, _SS_LOCK, _SS_COOKIE_DONE,
    ):
        st.session_state.pop(key, None)
    try:
        auth._clear_cookie(name=_ADMIN_COOKIE)
    except Exception:
        pass
    try:
        if _ADMIN_COOKIE in st.query_params:
            del st.query_params[_ADMIN_COOKIE]
    except Exception:
        pass
    st.rerun()


def _seconds_locked() -> int:
    until = float(st.session_state.get(_SS_LOCK, 0) or 0)
    return max(0, int(until - time.time()))


def _register_failure() -> None:
    fails = int(st.session_state.get(_SS_FAILS, 0) or 0) + 1
    st.session_state[_SS_FAILS] = fails
    if fails >= _MAX_FAILS:
        st.session_state[_SS_LOCK] = time.time() + _LOCK_SECONDS
        st.session_state[_SS_FAILS] = 0


def _set_stage(stage: str) -> None:
    st.session_state[_SS_STAGE] = stage


# --------------------------------------------------------------------------
# Screen routing
# --------------------------------------------------------------------------
def render_admin_gear(slot: Any) -> None:
    """Top-right gear. Public visitors see it too; clicking asks for admin
    credentials, while an already authenticated admin goes straight in."""
    if slot is None:
        return
    with slot:
        if st.button(
            "⚙️", key="hsi_admin_gear", help=t("adm_gear_help"),
            use_container_width=True,
        ):
            if str(st.session_state.get(_SS_STAGE) or "") in ("login", "panel"):
                return
            _set_stage("panel" if current_admin() else "login")
            st.rerun()


def render_admin_screen() -> bool:
    """Return True when the console owns the main area (dashboard skipped)."""
    stage = str(st.session_state.get(_SS_STAGE) or "")
    if stage not in ("login", "panel"):
        return False
    if stage == "panel" and not current_admin():
        stage = "login"
        _set_stage("login")
    if stage == "login":
        _render_login_screen()
    else:
        _render_panel()
    return True


def _finish_admin_login() -> None:
    """Shared success path for the button and the autofill retry."""
    st.session_state[_SS_USER] = _admin_user()
    st.session_state[_SS_TOKEN] = make_admin_token()
    st.session_state[_SS_COOKIE_DONE] = False
    st.session_state[_SS_FAILS] = 0
    st.session_state.pop(_SS_LOCK, None)
    st.session_state.pop(_SS_AUTOFILL_RETRY, None)
    # Keep the signed token in session_state only. Writing it into the URL
    # makes the browser navigate; on some Streamlit builds that drops session
    # state and bounces the admin back to login. The iframe cookie in
    # _persist_admin_session is the sole cross-refresh handoff.
    _set_stage("panel")
    st.rerun()


def _render_login_screen() -> None:
    st.title(t("adm_login_title"))
    st.caption(t("adm_login_hint"))
    # The autofill bridge is rendered once in app.main() and covers this form.
    if not admin_configured():
        st.error(t("adm_not_configured"))
    with st.container(border=True):
        username = st.text_input(
            t("adm_username"), key="hsi_adm_user", autocomplete="username"
        )
        password = st.text_input(
            t("adm_password"), type="password", key="hsi_adm_pw",
            autocomplete="current-password",
        )
        # During a button-triggered rerun Streamlit can briefly hand back an
        # empty string even though the widget still holds the typed value.
        username = username or str(st.session_state.get("hsi_adm_user") or "")
        password = password or str(st.session_state.get("hsi_adm_pw") or "")
        err = st.empty()
        # A browser-autofilled password reaches the DOM before Streamlit's
        # widget state. If the previous click saw an empty password, this run
        # has the synced value -- finish the sign-in without another click.
        _retry = st.session_state.pop(_SS_AUTOFILL_RETRY, None)
        _retry_failed = False
        if _retry == "admin":
            _u = str(st.session_state.get("hsi_adm_user") or "")
            _p = str(st.session_state.get("hsi_adm_pw") or "")
            if _u and _p and not _seconds_locked() and authenticate_admin(_u, _p):
                _finish_admin_login()
            elif not _p:
                _retry_failed = True
        col_login, col_back = st.columns([1, 1])
        with col_login:
            go = st.button(
                t("adm_login_btn"), type="primary", use_container_width=True,
                key="hsi_adm_login_btn", disabled=not admin_configured(),
            )
        with col_back:
            if st.button(t("adm_back"), use_container_width=True, key="hsi_adm_back"):
                _set_stage("")
                st.rerun()
        if go:
            locked = _seconds_locked()
            if locked > 0:
                err.warning(t("adm_login_locked", seconds=locked))
            elif authenticate_admin(username, password):
                _finish_admin_login()
            # user_ok=True with pw_len=0 is the exact signature of a
            # browser-autofilled password that never reached widget state.
            # Not a genuine failed attempt: never count it toward the lockout.
            elif username and not password:
                if _retry_failed:
                    err.warning(t("adm_login_autofill_hint"))
                else:
                    st.session_state[_SS_AUTOFILL_RETRY] = "admin"
                    time.sleep(0.8)
                    st.rerun()
            else:
                _register_failure()
                err.error(t("adm_login_failed"))
        elif _retry_failed:
            err.warning(t("adm_login_autofill_hint"))
    st.caption(t("adm_security_note"))


# --------------------------------------------------------------------------
# User management
# --------------------------------------------------------------------------
def _tier_label(tier: str) -> str:
    return t("adm_tier_pro") if tier == "pro" else t("adm_tier_free")


def _status_label(active: bool) -> str:
    return t("adm_status_active") if active else t("adm_status_disabled")


def _accounts_table(accounts: List[Dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for a in accounts:
        rows.append(
            {
                t("adm_col_email"): a["email"],
                t("adm_col_tier"): _tier_label(a["tier"]),
                t("adm_col_status"): _status_label(a["active"]),
                t("adm_col_used"): a["used"],
                t("adm_col_remaining"): (
                    t("adm_unlimited") if a["remaining"] is None else a["remaining"]
                ),
                t("adm_col_login_count"): a["login_count"],
                t("adm_col_created"): a["created_at"],
                t("adm_col_last_login"): a["last_login"] or "—",
            }
        )
    return pd.DataFrame(rows)


def _guests_table(guests: List[Dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for g in guests:
        rows.append(
            {
                t("adm_col_guest_id"): g["guest_id"],
                t("adm_col_used"): g["used"],
                t("adm_col_remaining"): g["remaining"],
                t("adm_col_manual_refresh"): g["manual_refresh"],
                t("adm_col_excel_export"): g["excel_export"],
                t("adm_col_ai_insight"): g["ai_insight"],
                t("adm_col_backtest"): g.get("backtest", 0),
                t("adm_col_first_seen"): g["first_seen"],
                t("adm_col_last_seen"): g["last_seen"],
            }
        )
    return pd.DataFrame(rows)


def _render_panel() -> None:
    store.init_db()
    user = current_admin() or _admin_user()
    head, back, out = st.columns([4, 1, 1])
    with head:
        st.title(t("adm_panel_title"))
        st.caption(t("adm_signed_in", user=user))
    with back:
        if st.button(t("adm_back"), use_container_width=True, key="hsi_adm_panel_back"):
            _set_stage("")
            st.rerun()
    with out:
        if st.button(t("adm_logout"), use_container_width=True, key="hsi_adm_logout"):
            logout_admin()

    accounts = store.list_accounts()
    st.caption(t("adm_total_users", n=len(accounts)))
    if accounts:
        st.dataframe(
            _accounts_table(accounts), use_container_width=True, hide_index=True,
            height=min(320, 44 + 36 * len(accounts)),
        )
    else:
        st.info(t("adm_no_users"))

    # --- anonymous guest usage (no account, keyed by browser cookie) ------
    guests = store.list_guest_activity()
    with st.expander(t("adm_guests_title"), expanded=False):
        st.caption(t("adm_total_guests", n=len(guests)))
        if guests:
            st.dataframe(
                _guests_table(guests), use_container_width=True, hide_index=True,
                height=min(320, 44 + 36 * len(guests)),
            )
            st.caption(t("adm_guests_note"))
        else:
            st.caption(t("adm_no_guests"))

    # --- create -----------------------------------------------------------
    with st.expander(t("adm_add_title"), expanded=False):
        new_email = st.text_input(t("adm_add_email"), key="hsi_adm_new_email")
        new_pw = st.text_input(
            t("adm_add_password"), value=DEFAULT_PASSWORD, key="hsi_adm_new_pw"
        )
        new_tier = st.selectbox(
            t("adm_add_tier"), ["free", "pro"],
            format_func=_tier_label, key="hsi_adm_new_tier",
        )
        msg = st.empty()
        if st.button(t("adm_add_submit"), type="primary", key="hsi_adm_add_btn"):
            ok, reason = store.admin_create_user(new_email, new_pw, new_tier)
            if ok:
                msg.success(
                    t("adm_add_ok", email=(new_email or "").strip().lower(),
                      password=new_pw or DEFAULT_PASSWORD)
                )
                st.rerun()
            elif reason == "exists":
                msg.error(t("adm_add_err_exists"))
            elif reason == "bad_email":
                msg.error(t("adm_add_err_email"))
            elif reason == "short_password":
                msg.error(t("adm_add_err_pw"))
            else:
                msg.error(t("adm_op_fail"))

    # --- manage one account ----------------------------------------------
    if not accounts:
        st.caption(t("adm_security_note"))
        return
    st.subheader(t("adm_manage_title"))
    emails = [a["email"] for a in accounts]
    target = st.selectbox(t("adm_select_user"), emails, key="hsi_adm_target")
    selected = next((a for a in accounts if a["email"] == target), None)
    if not selected:
        return

    with st.expander(t("adm_recent_logins"), expanded=False):
        logins = selected["recent_logins"]
        if logins:
            for i, ts in enumerate(logins, 1):
                st.caption(f"{i}. {ts}")
        else:
            st.caption(t("adm_no_logins"))

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button(t("adm_set_pro"), use_container_width=True, key="hsi_adm_pro"):
            if store.admin_set_tier(target, "pro"):
                st.success(t("adm_op_ok", email=target)); st.rerun()
            else:
                st.error(t("adm_op_fail"))
    with c2:
        if st.button(t("adm_set_free"), use_container_width=True, key="hsi_adm_free"):
            if store.admin_set_tier(target, "free"):
                st.success(t("adm_op_ok", email=target)); st.rerun()
            else:
                st.error(t("adm_op_fail"))
    with c3:
        toggle_label = (
            t("adm_disable") if selected["active"] else t("adm_enable")
        )
        if st.button(toggle_label, use_container_width=True, key="hsi_adm_toggle"):
            if store.admin_set_active(target, not selected["active"]):
                st.success(t("adm_op_ok", email=target)); st.rerun()
            else:
                st.error(t("adm_op_fail"))

    c4, c5 = st.columns(2)
    with c4:
        if st.button(t("adm_reset_usage"), use_container_width=True,
                     key="hsi_adm_reset_usage"):
            if store.admin_reset_usage(target):
                st.success(t("adm_op_ok", email=target)); st.rerun()
            else:
                st.error(t("adm_op_fail"))
    with c5:
        reset_pw = st.text_input(
            t("adm_new_pw"), value=DEFAULT_PASSWORD, key="hsi_adm_reset_pw"
        )
        if st.button(t("adm_reset_pw_btn"), use_container_width=True,
                     key="hsi_adm_reset_pw_btn"):
            ok, _reason = store.admin_set_password(target, reset_pw)
            if ok:
                st.success(t("adm_reset_pw_ok", password=reset_pw or DEFAULT_PASSWORD))
            else:
                st.error(t("adm_op_fail"))

    st.divider()
    st.warning(t("adm_delete_warn"))
    confirm = st.checkbox(t("adm_delete_confirm"), key="hsi_adm_delete_confirm")
    if st.button(
        t("adm_delete"), type="secondary", key="hsi_adm_delete_btn",
        disabled=not confirm,
    ):
        ok, _reason = store.admin_delete_user(target)
        if ok:
            st.success(t("adm_delete_ok", email=target))
            st.rerun()
        else:
            st.error(t("adm_op_fail"))
    st.caption(t("adm_security_note"))
