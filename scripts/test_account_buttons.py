"""Sidebar sign-in / sign-out buttons.

Anonymous visitors see a sign-in button (opens the existing account dialog);
signed-in users see a sign-out button that clears session state, the auth
cookie and any URL token.

Run: .venv/Scripts/python.exe scripts/test_account_buttons.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_acct_buttons_")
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

from streamlit.testing.v1 import AppTest  # noqa: E402
from hsi_dashboard import store  # noqa: E402

APP = os.path.join(ROOT, "app.py")
EMAIL = "member@example.com"


def _button(at: AppTest, key: str):
    for b in at.get("button"):
        if getattr(b, "key", None) == key:
            return b
    return None


def test_anonymous_sees_sign_in_not_sign_out() -> None:
    at = AppTest.from_file(APP, default_timeout=90).run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert _button(at, "acct_login_btn") is not None, [
        str(b.label) for b in at.get("button")
    ]
    assert _button(at, "acct_logout_btn") is None
    print("  PASS anonymous: sidebar shows sign-in, no sign-out")


def test_signed_in_sees_sign_out_and_click_clears_session() -> None:
    store.init_db()
    ok, _ = store.create_user(EMAIL, "password123")
    assert ok
    at = AppTest.from_file(APP, default_timeout=90).run()
    at.session_state["acct_email"] = EMAIL
    at.run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert _button(at, "acct_logout_btn") is not None
    assert _button(at, "acct_login_btn") is None

    _button(at, "acct_logout_btn").click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert not at.session_state.get("acct_email"), "session must be cleared"
    assert _button(at, "acct_login_btn") is not None
    assert _button(at, "acct_logout_btn") is None
    print("  PASS signed-in: sidebar shows sign-out; click returns to guest")


def test_sign_out_drops_the_url_token() -> None:
    at = AppTest.from_file(APP, default_timeout=90).run()
    at.query_params["hsi_auth"] = "fake-token"
    at.session_state["acct_email"] = EMAIL
    at.run()
    btn = _button(at, "acct_logout_btn")
    assert btn is not None
    btn.click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert not at.query_params.get("hsi_auth"), dict(at.query_params)
    print("  PASS sign-out drops the URL token")


def test_sign_out_survives_stale_request_snapshot() -> None:
    """A still-valid token in the page-load snapshot must not undo sign-out.

    Streamlit's ``st.context.cookies`` / query params reflect the original page
    load, so popping session state alone re-authenticated the user on rerun.
    """
    from unittest import mock

    store.init_db()
    token = store.make_token(EMAIL)
    with mock.patch("hsi_dashboard.auth._token_from_request", return_value=token):
        at = AppTest.from_file(APP, default_timeout=90).run()
        assert _button(at, "acct_logout_btn") is not None, "token should sign in"
        _button(at, "acct_logout_btn").click().run()
        assert not [e.value for e in at.exception], [e.value for e in at.exception]
        at.run()
        assert not at.session_state.get("acct_email"), "stale token must not re-sign-in"
        assert _button(at, "acct_login_btn") is not None
        assert _button(at, "acct_logout_btn") is None
    print("  PASS sign-out survives the stale cookie/token snapshot")


def test_primary_and_auth_buttons_share_one_row() -> None:
    at = AppTest.from_file(APP, default_timeout=90).run()
    cols = [n for n in at._tree if getattr(n, "type", "") == "column"]
    assert len(cols) >= 2, "sidebar buttons should sit in one column row"
    print("  PASS sidebar buttons are laid out side by side")


def main() -> None:
    test_anonymous_sees_sign_in_not_sign_out()
    test_signed_in_sees_sign_out_and_click_clears_session()
    test_sign_out_drops_the_url_token()
    test_sign_out_survives_stale_request_snapshot()
    test_primary_and_auth_buttons_share_one_row()
    print("ACCOUNT BUTTON TESTS PASSED")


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
