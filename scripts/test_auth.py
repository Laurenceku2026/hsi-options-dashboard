"""Unit tests for the file-backed authentication module.

Run from anywhere:
    .venv/Scripts/python.exe scripts/test_auth.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Point the store and signing key at a throwaway location BEFORE importing auth.
_TMP = tempfile.mkdtemp(prefix="hsi-auth-test-")
os.environ["HSI_USERS_PATH"] = str(Path(_TMP) / "users.json")
os.environ["HSI_AUTH_SECRET_FILE"] = str(Path(_TMP) / ".auth_secret")
os.environ["HSI_AUTH_SECRET"] = "test-fixed-secret"

# Deliberately fake, test-only credentials. Never put a real account password
# in source control (this repository is public).
_TEST_PW = "unit-test-only-pass-2026"
_TEST_USER = "test_admin"

from hsi_dashboard import auth  # noqa: E402


def _reset() -> None:
    p = Path(os.environ["HSI_USERS_PATH"])
    if p.exists():
        p.unlink()
    auth.save_users(auth._empty_doc())


def main() -> None:
    _reset()
    assert auth.load_users()[1] is None, "fresh store must be readable"
    assert not auth.authenticate("nobody", "whatever")[0], "unknown user rejected"

    # Password hashing is salted and never stores plaintext.
    rec = auth.hash_password(_TEST_PW)
    assert _TEST_PW not in json.dumps(rec), "plaintext leaked into record"
    assert auth.verify_password(_TEST_PW, rec)
    assert not auth.verify_password(_TEST_PW + "-typo", rec)
    rec2 = auth.hash_password(_TEST_PW)
    assert rec["hash"] != rec2["hash"], "salt must differ between records"

    # Create / authenticate / role.
    assert auth.create_user(_TEST_USER, _TEST_PW, "admin") == (True, "created")
    assert auth.create_user(_TEST_USER, _TEST_PW, "admin")[1] == "exists"
    assert auth.create_user("x", _TEST_PW, "admin")[1] == "bad_username"
    assert auth.create_user("shorty", "abc", "viewer")[1] == "short_password"
    assert auth.create_user("badrole", "abcdefgh", "owner")[1] == "bad_role"
    assert auth.authenticate(_TEST_USER, _TEST_PW) == (True, "ok")
    assert auth.authenticate(_TEST_USER, "wrong-password")[1] == "invalid"
    assert auth.get_user(_TEST_USER)["role"] == "admin"
    print("OK  hashing + create + authenticate")

    # Tokens: signed, expiring, bound to the password hash prefix.
    tok = auth.make_token(_TEST_USER)
    assert auth.verify_token(tok) == _TEST_USER
    assert auth.verify_token(tok[:-1] + ("0" if tok[-1] != "0" else "1")) is None
    assert auth.verify_token("garbage") is None
    expired = auth.make_token(_TEST_USER, ttl=-10)
    assert auth.verify_token(expired) is None, "expired token must be rejected"
    print("OK  token sign / tamper / expiry")

    # Password change invalidates previously issued sessions.
    assert auth.change_password(
        _TEST_USER, "changed-test-pass-2026", _TEST_PW
    ) == (True, "changed")
    assert auth.verify_token(tok) is None, "old session must die on password change"
    assert auth.verify_token(auth.make_token(_TEST_USER)) == _TEST_USER
    assert auth.change_password(
        _TEST_USER, "another-test-pass-2026", "wrong-old"
    )[1] == "wrong_old_password"
    print("OK  password change invalidates sessions")

    # Disabling a user blocks both login and existing sessions.
    view_pw = "viewer-test-pass-2026"
    assert auth.create_user("viewer1", view_pw, "viewer") == (True, "created")
    vtok = auth.make_token("viewer1")
    assert auth.set_active("viewer1", False) == (True, "updated")
    assert auth.authenticate("viewer1", view_pw)[1] == "disabled"
    assert auth.verify_token(vtok) is None
    assert auth.set_active("viewer1", True)[1] == "updated"
    assert auth.verify_token(auth.make_token("viewer1")) == "viewer1"
    print("OK  enable / disable")

    # User list contains no secrets.
    rows = auth.list_users()
    assert len(rows) == 2, rows
    dumped = json.dumps(rows, ensure_ascii=False)
    assert "hash" not in dumped and "salt" not in dumped, "list_users leaked hashes"
    assert {r["username"] for r in rows} == {_TEST_USER, "viewer1"}
    print("OK  list_users has no password material")

    # File permissions and corrupt-store fail-closed behaviour.
    # Windows cannot express POSIX 0600 via os.chmod; verify on POSIX only.
    if sys.platform != "win32":
        mode = oct(Path(os.environ["HSI_USERS_PATH"]).stat().st_mode & 0o777)
        assert mode == "0o600", mode
    Path(os.environ["HSI_USERS_PATH"]).write_text("{broken", encoding="utf-8")
    doc, err = auth.load_users()
    assert err is not None and doc["users"] == {}, "corrupt store must fail closed"
    assert auth.create_user("anyone", "abcdefgh", "viewer")[1] == "users_file_corrupt"
    assert auth.authenticate("anyone", "abcdefgh")[1] == "invalid"
    print("OK  0600 permissions + corrupt store fails closed")

    _reset()
    print("AUTH TESTS PASSED")


if __name__ == "__main__":
    main()
