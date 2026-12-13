"""Unit tests for the admin-console store layer (isolated temporary DB).

Run: .venv/Scripts/python.exe scripts/test_admin_store.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_admin_store_")
os.environ["HSI_DB_PATH"] = os.path.join(_TMP, "test.sqlite3")
os.environ["HSI_AUTH_SECRET"] = "unit-test-only-signing-secret"

from hsi_dashboard import store  # noqa: E402


def _ok(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print("  PASS", msg)


def main() -> None:
    store.init_db()
    conn = store._connect()
    tables = {
        r["name"]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    conn.close()
    _ok("login_history" in tables, "login_history table created by init_db()")

    # Public sign-up still enforces the 8-character minimum.
    ok, reason = store.create_user("public@example.com", "1234567")
    _ok(not ok and reason == "short_password", "public sign-up rejects 7-char password")
    ok, reason = store.create_user("public@example.com", "longenough")
    _ok(ok, "public sign-up accepts >= 8 chars")

    # Admin-created accounts may use the short preset password.
    ok, reason = store.admin_create_user("preset@example.com", "1234567")
    _ok(ok and reason == "created", "admin_create_user accepts preset 1234567")
    _ok(
        store.authenticate("preset@example.com", "1234567") == (True, "ok"),
        "preset password actually signs in",
    )
    ok2, _ = store.admin_create_user("pro@example.com", "1234567", tier="pro")
    _ok(ok2 and store.quota_status("pro@example.com")["unlimited"], "admin can create a Pro user")

    # Sign-in history: keep all rows, surface only the last five.
    for _ in range(7):
        store.record_login("preset@example.com")
    recent = store.recent_logins("preset@example.com")
    _ok(len(recent) == 5, "recent_logins returns exactly 5 entries")
    accounts = {a["email"]: a for a in store.list_accounts()}
    _ok(accounts["preset@example.com"]["login_count"] == 7, "login_count counts every sign-in")
    _ok(bool(accounts["preset@example.com"]["last_login"]), "last_login denormalised")
    _ok(len(accounts["preset@example.com"]["recent_logins"]) == 5, "list_accounts embeds last 5")

    # Rotating a password invalidates previously issued tokens.
    old_token = store.make_token("preset@example.com")
    _ok(store.verify_token(old_token) == "preset@example.com", "token valid before password change")
    ok, reason = store.admin_set_password("preset@example.com", "newpass1")
    _ok(ok and reason == "changed", "admin_set_password succeeds")
    _ok(store.verify_token(old_token) is None, "old token invalid after password change")
    _ok(
        store.authenticate("preset@example.com", "newpass1") == (True, "ok"),
        "new password signs in",
    )

    # Enable / disable, tier and usage reset.
    _ok(store.admin_set_active("preset@example.com", False), "admin_set_active disables")
    _ok(
        store.authenticate("preset@example.com", "newpass1") == (False, "disabled"),
        "disabled account cannot sign in",
    )
    _ok(store.admin_set_active("preset@example.com", True), "admin_set_active re-enables")
    _ok(store.admin_set_tier("preset@example.com", "pro"), "admin_set_tier upgrades")
    _ok(store.quota_status("preset@example.com")["unlimited"], "tier change reflected in quota")
    _ok(store.admin_set_tier("preset@example.com", "free"), "admin_set_tier downgrades")

    allowed, _, _ = store.consume(
        "preset@example.com", "excel_export", "admin-test-charge-1"
    )
    _ok(allowed and store.quota_status("preset@example.com")["used"] == 1, "quota charge still works")
    _ok(store.admin_reset_usage("preset@example.com"), "admin_reset_usage succeeds")
    _ok(store.quota_status("preset@example.com")["used"] == 0, "used count reset to zero")

    # Deletion cascades local rows only; Stripe is untouched by design.
    store.upsert_subscription(
        "sub_admin_test", email="preset@example.com",
        customer_id="cus_admin_test", status="active", metadata_app="hsi",
    )
    ok, reason = store.admin_delete_user("preset@example.com")
    _ok(ok and reason == "deleted", "admin_delete_user removes account")
    _ok(store.get_account("preset@example.com") is None, "account row gone")
    _ok(store.recent_logins("preset@example.com") == [], "login history removed")
    conn = store._connect()
    left = conn.execute(
        "SELECT COUNT(*) AS n FROM subscriptions WHERE email='preset@example.com'"
    ).fetchone()["n"]
    conn.close()
    _ok(int(left) == 0, "subscription rows removed with the account")
    ok, reason = store.admin_delete_user("preset@example.com")
    _ok(not ok and reason == "no_user", "deleting a missing account fails cleanly")

    print("ADMIN STORE TESTS PASSED")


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
