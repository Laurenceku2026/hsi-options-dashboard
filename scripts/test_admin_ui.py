"""AppTest: admin gear, sign-in, user management, and public-board fallback.

Uses throwaway credentials and a temporary database; never touches the real
account store. Run: .venv/Scripts/python.exe scripts/test_admin_ui.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_admin_ui_")
os.environ.pop("HSI_ADMIN_PASSWORD_SHA256", None)
os.environ.update(
    {
        "HSI_DB_PATH": os.path.join(_TMP, "test.sqlite3"),
        "HSI_AUTH_SECRET": "unit-test-only-signing-secret",
        "HSI_ADMIN_USER": "Laurence_ku",
        "HSI_ADMIN_PASSWORD": "UnitTestAdmin#2026",  # NOT the production password
        "USE_MOCK_DATA": "true",
        "ENABLE_LIVE_OPEND": "false",
    }
)

from streamlit.testing.v1 import AppTest  # noqa: E402
from hsi_dashboard import store  # noqa: E402

APP = os.path.join(ROOT, "app.py")
_STAGE = "hsi_admin_stage"


def _app() -> AppTest:
    return AppTest.from_file(APP, default_timeout=90)


def _by_key(elements, key: str):
    for e in elements:
        if getattr(e, "key", None) == key:
            return e
    raise AssertionError(f"element with key={key!r} not found")


def _click(at: AppTest, key: str) -> None:
    _by_key(at.get("button"), key).click().run()


def _set(at: AppTest, key: str, value: str) -> None:
    _by_key(at.get("text_input"), key).set_value(value).run()


def _no_exceptions(at: AppTest) -> None:
    errs = [e.value for e in at.exception]
    assert not errs, errs


def test_visitor_still_public_with_gear() -> None:
    at = _app().run()
    _no_exceptions(at)
    assert len(at.tabs) == 5, "public dashboard must render without signing in"
    gear = [b for b in at.get("button") if "⚙️" in str(b.label)]
    assert len(gear) == 1, "exactly one top-right admin gear"
    assert at.session_state.get(_STAGE, "") in ("", None)
    print("  PASS public board: 2 top-level tabs + 3 board tabs + 1 gear, no login gate")


def test_gear_opens_admin_login() -> None:
    at = _app().run()
    _click(at, "hsi_admin_gear")
    _no_exceptions(at)
    assert at.session_state[_STAGE] == "login"
    assert len(at.tabs) == 0, "dashboard replaced by admin sign-in"
    assert len(at.get("text_input")) >= 2, "admin account/password fields present"
    labels = [str(b.label) for b in at.get("button")]
    assert any(
        "登入管理後台" in s or "Open admin console" in s for s in labels
    ), labels
    print("  PASS gear -> admin sign-in screen (dashboard skipped)")


def test_wrong_password_stays_on_login() -> None:
    at = _app().run()
    _click(at, "hsi_admin_gear")
    _set(at, "hsi_adm_user", "Laurence_ku")
    _set(at, "hsi_adm_pw", "definitely-wrong")
    _click(at, "hsi_adm_login_btn")
    _no_exceptions(at)
    assert at.session_state[_STAGE] == "login"
    assert "hsi_admin_user" not in at.session_state
    assert len(at.tabs) == 0
    print("  PASS wrong password refused, no admin session issued")


def test_correct_password_opens_panel_and_manages_users() -> None:
    at = _app().run()
    _click(at, "hsi_admin_gear")
    _set(at, "hsi_adm_user", "Laurence_ku")
    _set(at, "hsi_adm_pw", "UnitTestAdmin#2026")
    _click(at, "hsi_adm_login_btn")
    _no_exceptions(at)
    assert at.session_state[_STAGE] == "panel"
    assert at.session_state["hsi_admin_user"] == "Laurence_ku"
    assert len(at.tabs) == 0
    expanders = [str(e.label) for e in at.get("expander")]
    assert any("新增使用者" in s for s in expanders), expanders
    assert any("最後 5 次登入時間" in s for s in expanders), expanders
    print("  PASS admin panel: user table, add-user form, last-5-logins view")

    # Create a user with the preset password through the actual UI.
    _set(at, "hsi_adm_new_email", "adm_created@example.com")
    _click(at, "hsi_adm_add_btn")
    _no_exceptions(at)
    assert store.get_account("adm_created@example.com") is not None, "user not created"
    assert store.authenticate("adm_created@example.com", "1234567") == (True, "ok")
    print("  PASS add user via UI with preset password 1234567")

    # A paid user's tier and login history are visible in the admin table.
    store.admin_set_tier("adm_created@example.com", "pro")
    for _ in range(6):
        store.record_login("adm_created@example.com")
    rows = [a for a in store.list_accounts()
            if a["email"] == "adm_created@example.com"]
    assert rows and rows[0]["tier"] == "pro" and rows[0]["login_count"] == 6
    assert len(rows[0]["recent_logins"]) == 5
    print("  PASS list_accounts exposes tier + exactly last 5 sign-ins")

    # Return to the public board; the admin session itself is kept.
    _click(at, "hsi_adm_panel_back")
    _no_exceptions(at)
    assert len(at.tabs) == 5
    assert at.session_state.get(_STAGE, "") == ""
    print("  PASS back to board restores the public dashboard")

    # Re-enter (no password prompt) and sign out.
    _click(at, "hsi_admin_gear")
    assert at.session_state[_STAGE] == "panel"
    _click(at, "hsi_adm_logout")
    _no_exceptions(at)
    assert "hsi_admin_user" not in at.session_state
    assert len(at.tabs) == 5
    print("  PASS logout clears admin session and returns to board")


def test_admin_session_token_domain_separated() -> None:
    from hsi_dashboard import admin_ui

    token = admin_ui.make_admin_token()
    assert admin_ui._verify_admin_token(token) == "Laurence_ku"
    assert store.verify_token(token) is None, "admin token must not act as a user token"
    user_token = store.make_token("adm_created@example.com")
    assert admin_ui._verify_admin_token(user_token) is None, "user token must not open admin"
    print("  PASS admin and user session tokens are domain separated")


def test_ime_and_paste_variants() -> None:
    """Real browsers differ from AppTest: IME full-width symbols, zero-width
    characters, markdown-wrapped secrets and username capitalisation."""
    import contextlib
    import io

    from hsi_dashboard import admin_ui

    variants = [
        "UnitTestAdmin＃2026",          # full-width # from a Chinese IME
        "  UnitTestAdmin#2026  ",      # whitespace from copy/paste
        "`UnitTestAdmin#2026`",        # wrapped in markdown backticks
        "Unit\u200bTestAdmin#2026",    # zero-width space
        "UnitTestAdmin #2026",         # stray inner space
    ]
    users = ["Laurence_ku", "laurence_ku", "LAURENCE_KU", "Ｌａｕｒｅｎｃｅ＿ｋｕ"]
    for user in users:
        for pw in variants:
            assert admin_ui.authenticate_admin(user, pw) is True, (user, pw)
    print("  PASS IME / full-width / zero-width / wrapped / case variants accepted")

    assert admin_ui.authenticate_admin("Laurence_ku", "wrong") is False
    assert admin_ui.authenticate_admin("nobody", "UnitTestAdmin#2026") is False
    print("  PASS wrong credentials still rejected")

    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        admin_ui.authenticate_admin("Laurence_ku", "UnitTestAdmin#2026-wrong")
    log = buf.getvalue()
    assert "[hsi-admin-auth] FAIL" in log
    assert "UnitTestAdmin#2026-wrong" not in log, "diagnostic must not log plaintext"
    assert "pw_sha12=" in log and "pw_len=" in log
    print("  PASS failure diagnostic is redacted")


def test_multiple_digests() -> None:
    import hashlib

    from hsi_dashboard import admin_ui

    saved_plain = os.environ.pop("HSI_ADMIN_PASSWORD", None)
    saved_digest = os.environ.pop("HSI_ADMIN_PASSWORD_SHA256", None)
    try:
        # Test-only credential: never copy the real admin password into the
        # repository, even in a unit test.
        d1 = hashlib.sha256(b"UnitTest$Admin2026").hexdigest()
        d2 = hashlib.sha256(b"UnitTestAdmin2026").hexdigest()
        os.environ["HSI_ADMIN_PASSWORD_SHA256"] = d1 + "," + d2
        assert admin_ui.admin_configured() is True
        assert admin_ui.authenticate_admin("Laurence_ku", "UnitTest$Admin2026") is True
        assert admin_ui.authenticate_admin("Laurence_ku", "UnitTestAdmin2026") is True
        assert admin_ui.authenticate_admin("Laurence_ku", "UnitTest￥Admin2026") is True
        assert admin_ui.authenticate_admin("Laurence_ku", "nope") is False
        print("  PASS multiple digests + IME currency normalisation")
    finally:
        os.environ.pop("HSI_ADMIN_PASSWORD_SHA256", None)
        if saved_plain is not None:
            os.environ["HSI_ADMIN_PASSWORD"] = saved_plain
        if saved_digest is not None:
            os.environ["HSI_ADMIN_PASSWORD_SHA256"] = saved_digest


def main() -> None:
    store.init_db()
    # Seed one account so the "manage selected user" section (and its
    # last-5-sign-ins expander) is rendered from the very first panel view.
    store.admin_create_user("seed@example.com", "1234567")
    test_visitor_still_public_with_gear()
    test_gear_opens_admin_login()
    test_wrong_password_stays_on_login()
    test_correct_password_opens_panel_and_manages_users()
    test_admin_session_token_domain_separated()
    # Credentials pasted from chat/IM often carry surrounding whitespace.
    from hsi_dashboard import admin_ui
    assert admin_ui.authenticate_admin("Laurence_ku", "  UnitTestAdmin#2026  ") is True
    print("  PASS whitespace around pasted password is tolerated")
    test_ime_and_paste_variants()
    test_multiple_digests()
    print("ADMIN UI TESTS PASSED")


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
