"""Self-service password change for signed-in accounts.

Run: .venv/Scripts/python.exe scripts/test_change_password.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_change_pw_")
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
EMAIL = "changepw@example.com"
OLD = "password123"
NEW = "newpassword456"


def _button(at: AppTest, key: str):
    for b in at.get("button"):
        if getattr(b, "key", None) == key:
            return b
    return None


def test_store_change_password_rotates_hash_and_token() -> None:
    store.init_db()
    assert store.create_user(EMAIL, OLD)[0]
    old_token = store.make_token(EMAIL)
    assert store.verify_token(old_token) == EMAIL

    ok, reason = store.change_password(EMAIL, OLD, NEW)
    assert ok, reason
    assert store.verify_token(old_token) is None, "old session must be invalidated"
    assert store.authenticate(EMAIL, NEW) == (True, "ok")
    assert store.authenticate(EMAIL, OLD)[0] is False
    assert store.verify_token(store.make_token(EMAIL)) == EMAIL
    print("  PASS store: hash rotated, old token dead, new password works")


def test_store_change_password_rejects_bad_input() -> None:
    store.init_db()
    assert store.change_password(EMAIL, "wrong-password", "another789") == (
        False, "wrong_old_password"
    )
    assert store.change_password(EMAIL, NEW, "short") == (False, "short_password")
    assert store.change_password("nobody@example.com", NEW, "another789")[0] is False
    assert store.authenticate(EMAIL, NEW) == (True, "ok"), "password must be unchanged"
    print("  PASS store: wrong old / short new / unknown user rejected")


def test_sidebar_button_and_dialog() -> None:
    store.init_db()
    guest = AppTest.from_file(APP, default_timeout=90).run()
    assert not [e.value for e in guest.exception], [e.value for e in guest.exception]
    assert _button(guest, "acct_change_pw_btn") is None, "guests cannot change password"

    at = AppTest.from_file(APP, default_timeout=90).run()
    at.session_state["acct_email"] = EMAIL
    at.run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    btn = _button(at, "acct_change_pw_btn")
    assert btn is not None, [str(b.label) for b in at.get("button")]
    assert _button(at, "acct_logout_btn") is not None, "three buttons share one row"

    btn.click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    keys = {str(getattr(w, "key", "")) for w in at.get("text_input")}
    assert {"acct_pw_old", "acct_pw_new", "acct_pw_new2"} <= keys, keys
    print("  PASS sidebar: signed-in only, dialog renders three password fields")


def main() -> None:
    test_store_change_password_rotates_hash_and_token()
    test_store_change_password_rejects_bad_input()
    test_sidebar_button_and_dialog()
    print("CHANGE PASSWORD TESTS PASSED")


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
