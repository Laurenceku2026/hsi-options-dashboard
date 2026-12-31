"""Regression: browser password-manager autofill vs Streamlit widget state.

Run: .venv/Scripts/python.exe scripts/test_autofill_sync.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_autofill_")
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
from hsi_dashboard import admin_ui, autofill_sync, store  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

APP = os.path.join(ROOT, "app.py")
_STAGE = "hsi_admin_stage"
CHECKS = 0


def check(cond: bool, msg: str) -> None:
    global CHECKS
    assert cond, msg
    CHECKS += 1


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


def test_bridge_contract() -> None:
    js = autofill_sync._SYNC_JS
    check("window.parent" in js, "bridge reaches the parent document")
    check("HTMLInputElement.prototype" in js, "uses the native value setter")
    check("_valueTracker" in js, "detects React's controlled-input tracker")
    check("dispatchEvent(new Ev('input'" in js, "replays a bubbling input event")
    check('input[type="password"]' in js, "targets password inputs")
    check("setInterval(scan, 200)" in js, "polls for late autofill")
    check(":-webkit-autofill" in js, "has a fallback autofill detector")
    check("new WeakSet()" in js and "__hsiAutofillReplayLog" in js
          and "new WeakMap()" in js,
          "one-shot + per-element replay log prevent rerun storms")
    check("log.get(el)" in js and "rec.n >= 2" in js and "now - rec.t < 300" in js,
          "throttle is bounded per element, not global")
    check("__hsiAutofillSyncAt" not in js and "p[LAST]" not in js,
          "no global throttle that would starve a second password field")
    check("e.isTrusted" in js and "__hsiAutofillTypedElements" in js,
          "real keyboard/paste input marks an element as off-limits")
    check("typed.has(el)" in js, "manually edited fields are never replayed")
    check("tracker.setValue" not in js and "MAX" not in js,
          "no forced or repeated replay (would corrupt manual typing)")
    check('aria-label*="密碼"' in js, "covers the shown-password text field in the account dialog")
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    check("render_autofill_sync()" in src, "main() renders one bridge for the whole app")
    print("  PASS autofill bridge contract (19 checks)")


def test_reset_dialog_two_password_fields() -> None:
    """The reset dialog has two password inputs that both need the bridge."""
    src = open(os.path.join(ROOT, "hsi_dashboard", "account_ui.py"), encoding="utf-8").read()
    check(src.count('key="acct_reset_new"') == 1
          and src.count('key="acct_reset_new2"') == 1,
          "reset dialog renders exactly two password fields")
    check("(not new) != (not new2)" in src,
          "one empty field is treated as a sync race, not a mismatch")
    check("acct_reset_autofill_hint" in src,
          "mismatch message is replaced by an actionable hint for that case")
    for lang, needle in (("zh-Hant", "確認密碼還沒被程式讀到"),
                         ("en", "hasn't been read by the app")):
        check(needle in _MESSAGES[lang]["acct_reset_autofill_hint"],
              f"{lang} reset-dialog autofill hint present")
    print("  PASS reset dialog two-field sync (6 checks)")


def test_automatic_retry_contract() -> None:
    """The Python side must not depend on the JS bridge winning the race."""
    for name in ("account_ui.py", "admin_ui.py"):
        src = open(os.path.join(ROOT, "hsi_dashboard", name), encoding="utf-8").read()
        check("_SS_AUTOFILL_RETRY" in src, f"{name} keeps a retry intent in session_state")
        check("time.sleep(0.8)" in src and "st.rerun()" in src,
              f"{name} waits for widget state then reruns")
        check("st.session_state.get(" in src, f"{name} reads the synced widget value")
    admin = open(os.path.join(ROOT, "hsi_dashboard", "admin_ui.py"), encoding="utf-8").read()
    check("elif username and not password:" in admin
          and admin.index("elif username and not password:") < admin.index("_register_failure()\n                err.error"),
          "an autofill miss is not counted as a failed password attempt")
    check("_finish_admin_login()" in admin, "button and retry share one success path")
    print("  PASS automatic-retry contract (10 checks)")


def test_retry_completes_admin_sign_in() -> None:
    """Widget value arriving after the click still completes the login."""
    at = _app().run()
    _click(at, "hsi_admin_gear")
    _set(at, "hsi_adm_user", "Laurence_ku")
    _set(at, "hsi_adm_pw", "UnitTestAdmin#2026")
    # Simulate: the previous click set the retry flag, then the browser's
    # autofill bridge delivered the password to widget state.
    at.session_state["hsi_admin_autofill_retry"] = "admin"
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    check(at.session_state[_STAGE] == "panel", "autofill retry opens the admin panel")
    check(not at.session_state.get("hsi_admin_autofill_retry"), "retry flag consumed")
    print("  PASS retry completes admin sign-in (2 checks)")


def test_hint_messages() -> None:
    for lang, needle in (("zh-Hant", "自動填入"), ("en", "password-manager")):
        msg = _MESSAGES[lang]["adm_login_autofill_hint"]
        check(needle in msg, f"{lang} autofill hint present")
        check("刪一個字" in msg or "Delete any one" in msg, f"{lang} hint gives the workaround")
    for lang, needle in (("zh-Hant", "自動填入"), ("en", "sync issue")):
        check(needle in _MESSAGES[lang]["acct_autofill_hint"],
              f"{lang} account-dialog hint present")
    check(admin_ui._credential_candidates("") == [], "empty password yields no candidates")
    acct = open(os.path.join(ROOT, "hsi_dashboard", "account_ui.py"), encoding="utf-8").read()
    check("acct_autofill_hint" in acct, "account dialog uses the autofill hint")
    print("  PASS bilingual fallback hint + empty-password signature (8 checks)")


def test_empty_password_shows_autofill_hint() -> None:
    """The exact journald signature: user_ok=True, pw_len=0."""
    at = _app().run()
    _click(at, "hsi_admin_gear")
    _set(at, "hsi_adm_user", "Laurence_ku")
    _click(at, "hsi_adm_login_btn")
    assert not at.exception, [e.value for e in at.exception]
    check(at.session_state[_STAGE] == "login", "still on sign-in")
    warnings = [str(w.value) for w in at.get("markdown")] + [str(w.value) for w in at.warning]
    check(any("自動填入" in w or "password-manager" in w for w in warnings),
          "autofill-specific hint shown instead of a bare wrong-password error")
    check(not any("帳號或密碼錯誤" in str(e.value) for e in at.error),
          "generic wrong-password error suppressed for this signature")
    print("  PASS empty-password sign-in shows the actionable hint (4 checks)")


def test_normal_password_still_works() -> None:
    at = _app().run()
    _click(at, "hsi_admin_gear")
    _set(at, "hsi_adm_user", "Laurence_ku")
    _set(at, "hsi_adm_pw", "UnitTestAdmin#2026")
    _click(at, "hsi_adm_login_btn")
    assert not at.exception, [e.value for e in at.exception]
    check(at.session_state[_STAGE] == "panel", "correct password still opens the panel")
    print("  PASS normal sign-in unaffected (2 checks)")


def main() -> None:
    store.init_db()
    test_bridge_contract()
    test_reset_dialog_two_password_fields()
    test_automatic_retry_contract()
    test_retry_completes_admin_sign_in()
    test_hint_messages()
    test_empty_password_shows_autofill_hint()
    test_normal_password_still_works()
    print(f"AUTOFILL SYNC TESTS PASSED ({CHECKS} checks)")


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
