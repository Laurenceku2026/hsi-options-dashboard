"""Local, file-backed authentication for the HSI options dashboard.

No external identity provider: accounts live in ``data/users.json`` on the ECS
disk, passwords are PBKDF2-HMAC-SHA256 hashes, and sessions are HMAC-signed
tokens kept in a browser cookie. Everything uses the Python standard library
plus Streamlit, so deploying needs no new pip package.

Security contract
-----------------
* Plaintext passwords and the signing key are NEVER written to source files,
  Git, or logs. ``data/users.json`` and ``data/.auth_secret`` are git-ignored
  and created with 0600 permissions.
* The signing key comes from ``AUTH_SECRET_KEY`` in Streamlit Secrets (or the
  ``HSI_AUTH_SECRET`` environment variable); a random on-disk key is only a
  fallback for local development.
* Tokens embed a short prefix of the password hash, so changing a password or
  disabling a user immediately invalidates every existing session.
* This is a lightweight single-server guard, not an enterprise IAM. Pair it
  with TLS (Nginx) so credentials never travel over plain HTTP.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from hsi_dashboard.i18n import t

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
USERS_PATH = Path(os.environ.get("HSI_USERS_PATH", str(DATA_DIR / "users.json")))
SECRET_PATH = Path(
    os.environ.get("HSI_AUTH_SECRET_FILE", str(DATA_DIR / ".auth_secret"))
)

_PBKDF2_ITERATIONS = 260_000
_SALT_BYTES = 16
_DKLEN = 32
_TOKEN_TTL = 12 * 60 * 60
_COOKIE_NAME = "hsi_auth"
_MAX_FAILS = 5
_LOCK_SECONDS = 60

_SS_USER = "auth_user"
_SS_ROLE = "auth_role"
_SS_TOKEN = "auth_token"
_SS_REMEMBER = "auth_remember"
_SS_FAILS = "auth_fails"
_SS_LOCK = "auth_lock_until"
_SS_COOKIE_WRITTEN = "auth_cookie_written"


# --------------------------------------------------------------------------
# Pure logic: no Streamlit runtime access, directly unit-testable
# --------------------------------------------------------------------------
def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _server_secret() -> bytes:
    env = os.environ.get("HSI_AUTH_SECRET")
    if env:
        return env.encode("utf-8")
    try:
        import streamlit as st

        val = st.secrets.get("AUTH_SECRET_KEY")
        if val:
            return str(val).encode("utf-8")
    except Exception:
        pass
    if SECRET_PATH.exists():
        return SECRET_PATH.read_bytes().strip()
    raw = secrets.token_bytes(32)
    SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    SECRET_PATH.write_bytes(raw)
    try:
        os.chmod(SECRET_PATH, 0o600)
    except OSError:
        pass
    return raw


def hash_password(password: str, salt: Optional[bytes] = None) -> Dict[str, Any]:
    """Return a password record; never store the plaintext."""
    salt = salt or secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS, dklen=_DKLEN
    )
    return {
        "salt": salt.hex(),
        "hash": digest.hex(),
        "iterations": _PBKDF2_ITERATIONS,
    }


def verify_password(password: str, record: Dict[str, Any]) -> bool:
    try:
        salt = bytes.fromhex(record["salt"])
        expected = bytes.fromhex(record["hash"])
        iterations = int(record.get("iterations", _PBKDF2_ITERATIONS))
    except (KeyError, ValueError, TypeError):
        return False
    got = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations, dklen=len(expected)
    )
    return hmac.compare_digest(got, expected)


def _empty_doc() -> Dict[str, Any]:
    return {"version": 1, "users": {}}


def load_users() -> Tuple[Dict[str, Any], Optional[str]]:
    """Return (document, error). A corrupt file fails closed."""
    if not USERS_PATH.exists():
        return _empty_doc(), None
    try:
        doc = json.loads(USERS_PATH.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not isinstance(doc.get("users"), dict):
            return _empty_doc(), "invalid structure"
        return doc, None
    except (OSError, ValueError) as exc:
        return _empty_doc(), str(exc)


def save_users(doc: Dict[str, Any]) -> None:
    USERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = USERS_PATH.with_suffix(USERS_PATH.suffix + ".tmp")
    tmp.write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(tmp, USERS_PATH)
    try:
        os.chmod(USERS_PATH, 0o600)
    except OSError:
        pass


def _now_hk() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M %Z")


def get_user(username: str) -> Optional[Dict[str, Any]]:
    doc, _err = load_users()
    rec = doc["users"].get(username)
    return rec if isinstance(rec, dict) else None


def _valid_username(username: str) -> bool:
    if not (3 <= len(username) <= 64):
        return False
    return all(ch.isalnum() or ch in "_-.@" for ch in username)


def create_user(username: str, password: str, role: str = "viewer") -> Tuple[bool, str]:
    username = (username or "").strip()
    if not _valid_username(username):
        return False, "bad_username"
    if len(password or "") < 8:
        return False, "short_password"
    if role not in ("admin", "viewer"):
        return False, "bad_role"
    doc, err = load_users()
    if err:
        return False, "users_file_corrupt"
    if username in doc["users"]:
        return False, "exists"
    rec = hash_password(password)
    rec.update(
        {
            "role": role,
            "active": True,
            "created_at": _now_hk(),
            "last_login": "",
        }
    )
    doc["users"][username] = rec
    save_users(doc)
    return True, "created"


def change_password(
    username: str, new_password: str, old_password: Optional[str] = None
) -> Tuple[bool, str]:
    if len(new_password or "") < 8:
        return False, "short_password"
    doc, err = load_users()
    if err:
        return False, "users_file_corrupt"
    rec = doc["users"].get(username)
    if not isinstance(rec, dict):
        return False, "no_user"
    if old_password is not None and not verify_password(old_password, rec):
        return False, "wrong_old_password"
    fresh = hash_password(new_password)
    rec.update(fresh)
    rec["password_changed_at"] = _now_hk()
    # Invalidate outstanding sessions by rotating the embedded hash prefix.
    doc["users"][username] = rec
    save_users(doc)
    return True, "changed"


def set_active(username: str, active: bool) -> Tuple[bool, str]:
    doc, err = load_users()
    if err:
        return False, "users_file_corrupt"
    rec = doc["users"].get(username)
    if not isinstance(rec, dict):
        return False, "no_user"
    rec["active"] = bool(active)
    doc["users"][username] = rec
    save_users(doc)
    return True, "updated"


def touch_login(username: str) -> None:
    doc, err = load_users()
    if err:
        return
    rec = doc["users"].get(username)
    if isinstance(rec, dict):
        rec["last_login"] = _now_hk()
        save_users(doc)


def list_users() -> List[Dict[str, Any]]:
    doc, _err = load_users()
    out = []
    for name, rec in doc["users"].items():
        if not isinstance(rec, dict):
            continue
        out.append(
            {
                "username": name,
                "role": rec.get("role", "viewer"),
                "active": bool(rec.get("active", True)),
                "created_at": rec.get("created_at", ""),
                "last_login": rec.get("last_login", ""),
            }
        )
    return sorted(out, key=lambda r: r["username"])


def make_token(username: str, ttl: int = _TOKEN_TTL) -> str:
    rec = get_user(username) or {}
    prefix = str(rec.get("hash", ""))[:16]
    payload = {
        "u": username,
        "exp": int(time.time()) + ttl,
        "n": secrets.token_hex(8),
        "v": prefix,
    }
    body = _b64u_encode(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(_server_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(token: str) -> Optional[str]:
    """Return the username only when signature, expiry and account all check out."""
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    expected = hmac.new(
        _server_secret(), body.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64u_decode(body).decode("utf-8"))
        username = str(payload["u"])
        exp = int(payload["exp"])
        prefix = str(payload.get("v", ""))
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None
    if exp < int(time.time()):
        return None
    rec = get_user(username)
    if not rec or not rec.get("active", True):
        return None
    if prefix != str(rec.get("hash", ""))[:16]:
        return None
    return username


def authenticate(username: str, password: str) -> Tuple[bool, str]:
    """Pure credential check (rate limiting lives in the UI layer)."""
    username = (username or "").strip()
    rec = get_user(username)
    if rec is None:
        # Constant-ish work so a missing account is not trivially distinguishable.
        hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), b"\x00" * _SALT_BYTES,
            _PBKDF2_ITERATIONS, dklen=_DKLEN,
        )
        return False, "invalid"
    if not rec.get("active", True):
        return False, "disabled"
    if not verify_password(password, rec):
        return False, "invalid"
    return True, "ok"


# --------------------------------------------------------------------------
# Streamlit layer: session restore, cookie, gate, login page, admin gear
# --------------------------------------------------------------------------
def _write_cookie(
    token: str, max_age: int = _TOKEN_TTL, name: str = _COOKIE_NAME
) -> None:
    """Set a session cookie from a tiny same-origin iframe.

    ``name`` lets a second, independent session (the admin console) reuse the
    same handoff logic without sharing the ordinary user's cookie.
    """
    try:
        from streamlit.components.v1 import html as components_html

        safe = json.dumps(token)
        safe_name = json.dumps(name)
        js = (
            "<script>(function(){try{var p=window.parent;var s="
            "(p.location.protocol==='https:')?'; Secure':'';"
            f"p.document.cookie={safe_name}+'='+{safe}+'; path=/; max-age={max_age}; "
            "SameSite=Lax'+s;}catch(e){}})();</script>"
        )
        components_html(js, height=0, width=0)
    except Exception:
        pass


def _clear_cookie(name: str = _COOKIE_NAME) -> None:
    _write_cookie("", max_age=0, name=name)


def _token_from_request(name: str = _COOKIE_NAME) -> Optional[str]:
    import streamlit as st

    try:
        tok = st.context.cookies.get(name)
        if tok:
            return str(tok)
    except Exception:
        pass
    try:
        return str(st.query_params.get(name, "")) or None
    except Exception:
        return None


def current_user() -> Optional[str]:
    import streamlit as st

    user = st.session_state.get(_SS_USER)
    if user:
        return str(user)
    token = _token_from_request()
    if not token:
        return None
    username = verify_token(token)
    if not username:
        return None
    rec = get_user(username) or {}
    st.session_state[_SS_USER] = username
    st.session_state[_SS_ROLE] = rec.get("role", "viewer")
    st.session_state[_SS_TOKEN] = token
    st.session_state[_SS_REMEMBER] = True
    st.session_state[_SS_COOKIE_WRITTEN] = True
    return username


def current_role() -> str:
    import streamlit as st

    return str(st.session_state.get(_SS_ROLE, "viewer"))


def _persist_session() -> None:
    """Write the cookie once per session when 'remember me' is on."""
    import streamlit as st

    if not st.session_state.get(_SS_REMEMBER, True):
        return
    if st.session_state.get(_SS_COOKIE_WRITTEN):
        return
    token = st.session_state.get(_SS_TOKEN)
    if not token:
        return
    _write_cookie(str(token))
    st.session_state[_SS_COOKIE_WRITTEN] = True
    # Clean the one-shot URL token so the session string never lingers in the
    # address bar, browser history or Referer headers.
    try:
        if _COOKIE_NAME in st.query_params:
            del st.query_params[_COOKIE_NAME]
    except Exception:
        pass


def logout() -> None:
    import streamlit as st

    for key in (
        _SS_USER, _SS_ROLE, _SS_TOKEN, _SS_REMEMBER,
        _SS_FAILS, _SS_LOCK, _SS_COOKIE_WRITTEN,
    ):
        st.session_state.pop(key, None)
    _clear_cookie()
    try:
        if _COOKIE_NAME in st.query_params:
            del st.query_params[_COOKIE_NAME]
    except Exception:
        pass
    st.rerun()


def _render_login_page() -> None:
    import streamlit as st

    from hsi_dashboard.i18n import render_lang_select

    _doc, file_err = load_users()
    has_users = bool(_doc["users"])

    left, mid, right = st.columns([1, 1.15, 1])
    with mid:
        st.markdown("<div style='height:8vh'></div>", unsafe_allow_html=True)
        with st.container(border=True):
            lc, langc = st.columns([2.2, 1])
            with lc:
                st.markdown(f"#### {t('login_title')}")
            with langc:
                render_lang_select(key="login_lang_select")
            st.caption(t("login_hint"))
            st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
            username = st.text_input(
                t("login_username"), key="login_username", autocomplete="username"
            )
            password = st.text_input(
                t("login_password"), type="password", key="login_password"
            )
            remember = st.checkbox(
                t("login_remember"), value=True, key="login_remember"
            )
            st.markdown("<div style='height:4px'></div>", unsafe_allow_html=True)
            err_slot = st.empty()

            if file_err:
                err_slot.error(t("login_file_corrupt"))
            elif not has_users:
                err_slot.warning(t("login_no_admin"))

            if st.button(
                t("login_submit"), type="primary", use_container_width=True,
                key="login_submit",
            ):
                lock_left = _seconds_locked()
                if lock_left > 0:
                    err_slot.warning(t("login_locked", seconds=lock_left))
                else:
                    ok, _reason = authenticate(username, password)
                    if ok:
                        st.session_state[_SS_USER] = username.strip()
                        rec = get_user(username.strip()) or {}
                        st.session_state[_SS_ROLE] = rec.get("role", "viewer")
                        st.session_state[_SS_TOKEN] = make_token(username.strip())
                        st.session_state[_SS_REMEMBER] = bool(remember)
                        st.session_state[_SS_COOKIE_WRITTEN] = False
                        st.session_state[_SS_FAILS] = 0
                        st.session_state.pop(_SS_LOCK, None)
                        touch_login(username.strip())
                        # One-shot handoff: if the iframe cookie write is blocked
                        # by browser policy, the next run can still restore the
                        # session from the URL, then clears it immediately.
                        if remember:
                            try:
                                st.query_params[_COOKIE_NAME] = st.session_state[
                                    _SS_TOKEN
                                ]
                            except Exception:
                                pass
                        st.rerun()
                    _register_failure()
                    err_slot.error(t("login_failed"))
        st.caption(t("login_footer"))
    st.stop()


def _seconds_locked() -> int:
    import streamlit as st

    until = float(st.session_state.get(_SS_LOCK, 0) or 0)
    return max(0, int(until - time.time()))


def _register_failure() -> None:
    import streamlit as st

    fails = int(st.session_state.get(_SS_FAILS, 0) or 0) + 1
    st.session_state[_SS_FAILS] = fails
    if fails >= _MAX_FAILS:
        st.session_state[_SS_LOCK] = time.time() + _LOCK_SECONDS
        st.session_state[_SS_FAILS] = 0


def ensure_authenticated() -> bool:
    """Gate for main(): returns True when a valid session exists.

    Otherwise renders the login portal and calls st.stop(), so no dashboard
    widget (including the sidebar) is reachable without signing in.
    """
    if current_user():
        _persist_session()
        return True
    _render_login_page()
    return False


def render_admin_gear() -> None:
    """Top-right gear: opens an admin dialog (lazy, so first paint is unchanged)."""
    import streamlit as st

    username = current_user()
    if not username:
        return

    clicked = st.button(
        "⚙️",
        key="admin_gear_btn",
        use_container_width=True,
        help=t("admin_panel_title"),
    )
    if not clicked:
        return

    # Title is resolved per run, so it follows the language switch.
    @st.dialog(t("admin_panel_title"))
    def _admin_dialog(user: str) -> None:
        import pandas as pd

        role = current_role()
        rec = get_user(user) or {}
        st.caption(t("admin_signed_in", user=user, role=t(f"role_{role}")))
        st.caption(t("admin_last_login", ts=rec.get("last_login") or "—"))
        st.divider()

        with st.expander(t("admin_change_pw")):
            old = st.text_input(
                t("admin_old_pw"), type="password", key="adm_old_pw"
            )
            new = st.text_input(
                t("admin_new_pw"), type="password", key="adm_new_pw"
            )
            new2 = st.text_input(
                t("admin_new_pw_confirm"), type="password", key="adm_new_pw2"
            )
            if st.button(t("admin_save_pw"), key="adm_save_pw"):
                if new != new2:
                    st.error(t("admin_pw_mismatch"))
                else:
                    ok, reason = change_password(user, new, old)
                    if ok:
                        st.success(t("admin_pw_saved"))
                        st.session_state[_SS_TOKEN] = make_token(user)
                        st.session_state[_SS_COOKIE_WRITTEN] = False
                    else:
                        st.error(t(f"admin_err_{reason}"))

        if role == "admin":
            st.divider()
            st.markdown(f"**{t('admin_user_mgmt')}**")
            with st.expander(t("admin_add_user")):
                nu = st.text_input(t("admin_new_username"), key="adm_new_user")
                npw = st.text_input(
                    t("admin_new_user_pw"), type="password", key="adm_new_user_pw"
                )
                nrole = st.selectbox(
                    t("admin_new_user_role"),
                    ["viewer", "admin"],
                    format_func=lambda r: t(f"role_{r}"),
                    key="adm_new_user_role",
                )
                if st.button(t("admin_add_submit"), key="adm_add_submit"):
                    ok, reason = create_user(nu, npw, nrole)
                    if ok:
                        st.success(t("admin_add_done", user=nu.strip()))
                    else:
                        st.error(t(f"admin_err_{reason}"))
            rows = list_users()
            st.dataframe(
                pd.DataFrame(rows), use_container_width=True, hide_index=True,
                height=min(220, 40 + 35 * max(1, len(rows))),
            )
            st.caption(t("admin_no_self_signup"))

        st.divider()
        if st.button(t("admin_logout"), use_container_width=True, key="adm_logout"):
            logout()
        st.caption(t("admin_security_note"))

    _admin_dialog(username)
