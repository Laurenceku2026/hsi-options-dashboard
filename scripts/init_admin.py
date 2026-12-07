"""Create or update a local dashboard account.

Passwords are read from an environment variable (default ``HSI_ADMIN_PASSWORD``)
or an interactive prompt, and immediately converted to a PBKDF2 hash. The
plaintext is never written to disk, stdout, or the Git repository.

Usage (on the ECS server, as root):
    HSI_ADMIN_PASSWORD='<password>' /opt/hsi-options-dashboard/.venv/bin/python \
        scripts/init_admin.py --username <username> --role admin

To add more users later:
    HSI_ADMIN_PASSWORD='<password>' ... scripts/init_admin.py --username <username> --role viewer

The resulting store is ``data/users.json`` (chmod 600). Back it up together
with ``data/oi_snapshots.json``.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hsi_dashboard.auth import (  # noqa: E402
    USERS_PATH,
    change_password,
    create_user,
    list_users,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="Manage local dashboard accounts")
    ap.add_argument("--username", required=True)
    ap.add_argument("--role", choices=["admin", "viewer"], default="viewer")
    ap.add_argument("--password-env", default="HSI_ADMIN_PASSWORD")
    ap.add_argument("--reset", action="store_true", help="reset an existing password")
    args = ap.parse_args()

    password = os.environ.get(args.password_env)
    if not password:
        password = getpass.getpass("Password (min 8 chars): ")
    if len(password) < 8:
        print("ERROR: password must be at least 8 characters", file=sys.stderr)
        return 2

    if args.reset:
        ok, reason = change_password(args.username, password)
    else:
        ok, reason = create_user(args.username, password, args.role)
    if not ok:
        print(f"ERROR: {reason}", file=sys.stderr)
        return 1

    print(f"OK: {reason} for {args.username} (store: {USERS_PATH})")
    print(f"Accounts now: {len(list_users())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
