"""Self-service forgot-password / reset-link flow.

Run: .venv/Scripts/python.exe scripts/test_forgot_password.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_forgot_pw_")
os.environ.update(
    {
        "USE_MOCK_DATA": "true",
        "ENABLE_LIVE_OPEND": "false",
        "HSI_DB_PATH": os.path.join(_TMP, "test.sqlite3"),
        "HSI_AUTH_SECRET": "unit-test-only-signing-secret",
        "STRIPE_MODE": "test",
        "STRIPE_SECRET_KEY": "sk_test_unit_dummy",  # NOT a real key
        "HSI_PUBLIC_BASE_URL": "https://hsi.techlife-suite.com",
    }
)
for _key in (
    "HSI_SMTP_HOST", "HSI_SMTP_PORT", "HSI_SMTP_USER", "HSI_SMTP_PASSWORD",
    "HSI_SMTP_FROM", "HSI_SMTP_SECURITY", "HSI_SMTP_TIMEOUT",
):
    os.environ.pop(_key, None)

from streamlit.testing.v1 import AppTest  # noqa: E402
from hsi_dashboard import mailer, store  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

APP = os.path.join(ROOT, "app.py")
EMAIL = "forgot@example.com"
OLD = "password123"
NEW = "brandnew456"


def _button(at: AppTest, key: str):
    for b in at.get("button"):
        if getattr(b, "key", None) == key:
            return b
    return None


def _input(at: AppTest, key: str):
    for w in at.get("text_input"):
        if getattr(w, "key", None) == key:
            return w
    return None


def _radio(at: AppTest, key: str):
    for w in at.get("radio"):
        if getattr(w, "key", None) == key:
            return w
    return None


def _keys(at: AppTest, kind: str) -> set:
    return {str(getattr(w, "key", "")) for w in at.get(kind)}


def test_store_reset_token_lifecycle() -> None:
    store.init_db()
    assert store.create_user(EMAIL, OLD)[0]
    session = store.make_token(EMAIL)
    assert store.verify_token(session) == EMAIL

    token, status = store.request_password_reset(EMAIL.upper())
    assert status == "ok" and len(token) > 30, (status, token)
    assert store.peek_password_reset(token) == EMAIL
    # Only the digest is stored; the raw token never touches the DB.
    conn = sqlite3.connect(os.environ["HSI_DB_PATH"])
    hashes = [r[0] for r in conn.execute("SELECT token_hash FROM password_reset_tokens")]
    conn.close()
    assert token not in hashes and store._reset_hash(token) in hashes

    ok, reason = store.redeem_password_reset(token, "short")
    assert (ok, reason) == (False, "short_password")
    assert store.peek_password_reset(token) == EMAIL, "short password must not burn token"

    ok, reason = store.redeem_password_reset(token, NEW)
    assert (ok, reason) == (True, "ok"), reason
    assert store.authenticate(EMAIL, NEW) == (True, "ok")
    assert store.authenticate(EMAIL, OLD)[0] is False
    assert store.verify_token(session) is None, "old sessions must be invalidated"
    assert store.peek_password_reset(token) is None
    assert store.redeem_password_reset(token, "another789") == (False, "used")
    print("  PASS store: token lifecycle, digest-only storage, session invalidation")


def test_store_no_enumeration_rate_limit_and_expiry() -> None:
    rate_email = "rate@example.com"
    assert store.create_user(rate_email, OLD)[0]
    assert store.request_password_reset("not-an-email") == ("", "bad_email")
    assert store.request_password_reset("nobody@example.com") == ("", "no_user")
    token, status = store.request_password_reset(rate_email)
    assert status == "ok", status
    # Cooldown: a second request inside 60 seconds is throttled.
    assert store.request_password_reset(rate_email) == ("", "rate_limited")
    # Hourly cap even when the cooldown has elapsed.
    now = int(time.time())
    conn = sqlite3.connect(os.environ["HSI_DB_PATH"])
    conn.execute(
        "UPDATE password_reset_tokens SET created_at=? WHERE token_hash=?",
        (now - 120, store._reset_hash(token)),
    )
    conn.execute(
        "INSERT INTO password_reset_tokens (token_hash,email,expires_at,created_at)"
        " VALUES (?,?,?,?)", ("pad2", rate_email, now + 1800, now - 100),
    )
    conn.execute(
        "INSERT INTO password_reset_tokens (token_hash,email,expires_at,created_at)"
        " VALUES (?,?,?,?)", ("pad3", rate_email, now + 1800, now - 100),
    )
    conn.commit()
    conn.close()
    assert store.request_password_reset(rate_email) == ("", "rate_limited")
    # Expired tokens are neither previewable nor redeemable.
    conn = sqlite3.connect(os.environ["HSI_DB_PATH"])
    conn.execute(
        "UPDATE password_reset_tokens SET expires_at=? WHERE token_hash=?",
        (now - 1, store._reset_hash(token)),
    )
    conn.commit()
    conn.close()
    assert store.peek_password_reset(token) is None
    assert store.redeem_password_reset(token, "expired789") == (False, "expired")
    print("  PASS store: no enumeration, cooldown, hourly cap, expiry")


def test_mailer_config_and_delivery() -> None:
    assert not mailer.smtp_ready()
    assert mailer.send_password_reset_email(EMAIL, "https://x/?reset=t", "s", "b") == (
        False, "not_configured"
    )

    sent = {}

    class _FakeSMTP:
        def __init__(self, *a, **kw):
            sent["init"] = (a, kw)
        def ehlo(self): pass
        def starttls(self, context=None): sent["tls"] = True
        def login(self, u, p): sent["login"] = u
        def send_message(self, msg): sent["msg"] = msg
        def __enter__(self): return self
        def __exit__(self, *a): return False

    cfg = {
        "HSI_SMTP_HOST": "smtp.example.com",
        "HSI_SMTP_USER": "noreply@example.com",
        "HSI_SMTP_PASSWORD": "dummy-app-password",
    }
    with mock.patch.dict(os.environ, cfg), mock.patch.object(
        mailer.smtplib, "SMTP", _FakeSMTP
    ):
        assert mailer.smtp_ready()
        url = "https://hsi.techlife-suite.com/?reset=abc"
        ok, reason = mailer.send_password_reset_email(
            EMAIL, url, "Reset", f"link: {url}",
            html=mailer.render_reset_email_html(url),
        )
        assert (ok, reason) == (True, "sent"), reason
        assert sent["msg"]["To"] == EMAIL
        parts = {
            p.get_content_type(): p.get_content()
            for p in sent["msg"].walk()
            if p.get_content_type().startswith("text/")
        }
        assert url in parts["text/plain"]
        assert url in parts["text/html"]
        assert "恒指期權看板" in parts["text/html"]
        assert "HSI Options Dashboard" in parts["text/html"]
        assert sent["tls"] and sent["login"] == "noreply@example.com"
    print("  PASS mailer: not-configured fallback, bilingual HTML, SMTP delivery")


def test_i18n_keys_present_in_both_languages() -> None:
    keys = [
        "acct_forgot_link", "acct_forgot_hint", "acct_forgot_submit",
        "acct_forgot_back", "acct_forgot_sent", "acct_forgot_no_mail",
        "acct_forgot_throttled", "acct_reset_mail_subject",
        "acct_reset_mail_body", "acct_reset_title", "acct_reset_for",
        "acct_reset_new", "acct_reset_confirm", "acct_reset_submit",
        "acct_reset_done", "acct_reset_invalid",
    ]
    for lang in ("zh-Hant", "en"):
        for k in keys:
            assert k in _MESSAGES[lang], (lang, k)
    assert "{url}" in _MESSAGES["zh-Hant"]["acct_reset_mail_body"]
    assert "{url}" in _MESSAGES["en"]["acct_reset_mail_body"]
    print("  PASS i18n: 16 keys in both languages")


def test_login_dialog_forgot_password_view() -> None:
    at = AppTest.from_file(APP, default_timeout=90).run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    _button(at, "acct_login_btn").click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    radio = _radio(at, "acct_mode_radio")
    assert radio is not None, _keys(at, "radio")
    assert "忘記密碼" in [str(x) for x in radio.options], radio.options

    radio.set_value("忘記密碼").run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    keys = _keys(at, "text_input")
    assert "acct_forgot_email" in keys, keys
    assert _button(at, "acct_forgot_submit") is not None
    assert "acct_password_input" not in keys, "forgot view must not show the password field"

    _radio(at, "acct_mode_radio").set_value("登入").run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert "acct_email_input" in _keys(at, "text_input")
    print("  PASS UI: forgot tab -> forgot form -> back to login tab")


def test_forgot_submit_without_smtp_shows_honest_fallback() -> None:
    ui_email = "uiforgot@example.com"
    assert store.create_user(ui_email, OLD)[0]
    at = AppTest.from_file(APP, default_timeout=90).run()
    _button(at, "acct_login_btn").click().run()
    _radio(at, "acct_mode_radio").set_value("忘記密碼").run()
    _input(at, "acct_forgot_email").set_value(ui_email).run()
    _button(at, "acct_forgot_submit").click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    warnings = [str(w.value) for w in at.get("warning")]
    assert any("郵件服務尚未設定" in w for w in warnings), warnings
    conn = sqlite3.connect(os.environ["HSI_DB_PATH"])
    n = conn.execute(
        "SELECT COUNT(*) FROM password_reset_tokens WHERE email=?", (ui_email,)
    ).fetchone()[0]
    conn.close()
    assert n >= 1, "a request must still be recorded for admin follow-up"
    print("  PASS UI: no SMTP configured -> honest warning, no false 'sent' claim")


def test_reset_link_opens_dialog_and_signs_in() -> None:
    reset_email = "resetme@example.com"
    store.init_db()
    assert store.create_user(reset_email, OLD)[0]
    token, status = store.request_password_reset(reset_email)
    assert status == "ok", status
    at = AppTest.from_file(APP, default_timeout=90).run()
    at.query_params["reset"] = token
    at.run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert "acct_reset_new" in _keys(at, "text_input"), _keys(at, "text_input")
    assert not at.query_params.get("reset"), "token must be stripped from the URL"
    _input(at, "acct_reset_new").set_value(NEW).run()
    _input(at, "acct_reset_new2").set_value(NEW).run()
    _button(at, "acct_reset_submit").click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert at.session_state.get("acct_email") == reset_email, dict(at.session_state)
    assert store.authenticate(reset_email, NEW) == (True, "ok")
    assert store.peek_password_reset(token) is None, "token must be one-time"
    print("  PASS UI: reset link -> new password -> auto sign-in")


def main() -> None:
    test_store_reset_token_lifecycle()
    test_store_no_enumeration_rate_limit_and_expiry()
    test_mailer_config_and_delivery()
    test_i18n_keys_present_in_both_languages()
    test_login_dialog_forgot_password_view()
    test_forgot_submit_without_smtp_shows_honest_fallback()
    test_reset_link_opens_dialog_and_signs_in()
    print("FORGOT PASSWORD TESTS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            for p in Path(_TMP).glob("*"):
                p.unlink()
            Path(_TMP).rmdir()
        except OSError:
            pass
