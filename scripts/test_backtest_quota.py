"""A backtest run is a billable action, just like the live-board actions."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_TMP = tempfile.TemporaryDirectory(prefix="hsi-quota-")
os.environ["HSI_DB_PATH"] = str(Path(_TMP.name) / "billing.sqlite3")
os.environ["HSI_AUTH_SECRET_FILE"] = str(Path(_TMP.name) / ".auth_secret")

from hsi_dashboard import store  # noqa: E402


def main() -> None:
    store.init_db()
    assert "backtest" in store.ACTION_KEYS
    email = "free@example.com"
    assert store.create_user(email, "Passw0rd!")[0]
    assert store.quota_status(email)["remaining"] == store.FREE_QUOTA

    ok, reason, _ = store.consume(email, "backtest", f"{email}|backtest|n1")
    assert ok and reason == "charged", (ok, reason)
    assert store.quota_status(email)["remaining"] == store.FREE_QUOTA - 1
    print("OK  backtest charged once")

    ok, reason, _ = store.consume(email, "backtest", f"{email}|backtest|n1")
    assert ok and reason == "already_charged", "Streamlit reruns must not double-charge"
    assert store.quota_status(email)["remaining"] == store.FREE_QUOTA - 1
    print("OK  dedupe is idempotent")

    assert store.refund(email, f"{email}|backtest|n1")
    assert store.quota_status(email)["remaining"] == store.FREE_QUOTA
    print("OK  failed run refunds the credit")

    # Exhaust the quota with the other actions, then backtest is blocked too.
    for i in range(store.FREE_QUOTA):
        ok, _, _ = store.consume(email, "manual_refresh", f"{email}|manual_refresh|e{i}")
        assert ok
    ok, reason, status = store.consume(email, "backtest", f"{email}|backtest|n2")
    assert not ok and reason == "quota_exhausted" and status["remaining"] == 0
    print("OK  exhausted quota blocks backtest")

    # Pro accounts still record the event but are never charged.
    pro = "pro@example.com"
    assert store.create_user(pro, "Passw0rd!")[0]
    from hsi_dashboard import store as st_mod
    conn = st_mod._connect()
    conn.execute("UPDATE users SET subscription_tier='pro' WHERE email=?", (pro,))
    conn.commit()
    conn.close()
    ok, _, status = st_mod.consume(pro, "backtest", f"{pro}|backtest|p1")
    assert ok and status["unlimited"] and status["remaining"] is None
    print("OK  pro unlimited")

    # The admin guest table exposes the new column.
    st_mod.consume("guest:abc", "backtest", "guest:abc|backtest|g1")
    rows = st_mod.list_guest_activity()
    assert rows and rows[0]["backtest"] == 1, rows
    print("OK  admin guest list has backtest column")
    print("\nBACKTEST QUOTA TESTS PASSED")


if __name__ == "__main__":
    main()
