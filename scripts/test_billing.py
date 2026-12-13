"""Unit tests for the local quota store and webhook signature check.

    .venv/Scripts/python.exe scripts/test_billing.py
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi-billing-test-")
os.environ["HSI_DB_PATH"] = os.path.join(_TMP, "test.sqlite3")
os.environ["HSI_AUTH_SECRET_FILE"] = os.path.join(_TMP, ".auth_secret")
os.environ["HSI_AUTH_SECRET"] = "unit-test-secret-not-a-real-key"
for k in ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_MODE"):
    os.environ.pop(k, None)

from hsi_dashboard import billing, store, stripe_billing  # noqa: E402


def test_accounts_and_tokens() -> None:
    store.init_db()
    assert store.create_user("bad", "12345678")[0] is False
    assert store.create_user("user@example.com", "short")[0] is False
    ok, reason = store.create_user("User@Example.com", "correct-horse-8")
    assert ok, reason
    assert store.create_user("user@example.com", "correct-horse-8")[0] is False
    assert store.authenticate("user@example.com", "correct-horse-8")[0] is True
    assert store.authenticate("user@example.com", "wrong")[0] is False
    token = store.make_token("user@example.com")
    assert store.verify_token(token) == "user@example.com"
    assert store.verify_token(token + "x") is None


def test_quota_and_idempotency() -> None:
    actor = store.actor_key(None, "guest-abc")
    assert store.quota_status(actor)["remaining"] == store.FREE_QUOTA
    ok, reason, status = store.consume(actor, "manual_refresh", "d1")
    assert ok and reason == "charged" and status["remaining"] == 29
    ok, reason, status = store.consume(actor, "manual_refresh", "d1")
    assert ok and reason == "already_charged" and status["remaining"] == 29
    for i in range(2, store.FREE_QUOTA + 1):
        ok, _, _ = store.consume(actor, "ai_insight", f"d{i}")
        assert ok, i
    ok, reason, status = store.consume(actor, "excel_export", "overflow")
    assert not ok and reason == "quota_exhausted" and status["remaining"] == 0
    assert store.refund(actor, "d1")
    assert store.quota_status(actor)["remaining"] == 1
    assert store.consume(actor, "excel_export", "after-refund")[0] is True


def test_pro_is_unlimited_and_guest_merge() -> None:
    email = "pro@example.com"
    assert store.create_user(email, "password-123")[0] is True
    assert store.set_pro(email, "cus_test123")
    for i in range(45):
        ok, reason, q = store.consume(email, "ai_insight", f"pro-{i}")
        assert ok and q["unlimited"], (i, reason)
    assert store.quota_status(email)["remaining"] is None
    assert store.account_by_customer("cus_test123") == email
    assert store.set_free(email)
    assert store.quota_status(email)["remaining"] == store.FREE_QUOTA
    guest = store.actor_key(None, "guest-xyz")
    for i in range(3):
        assert store.consume(guest, "ai_insight", f"g{i}")[0]
    moved = store.merge_guest_usage("guest-xyz", email)
    assert moved == 3
    assert store.quota_status(email)["remaining"] == store.FREE_QUOTA - 3


def test_event_dedupe_and_subscription() -> None:
    assert store.mark_event_processed("evt_1", "invoice.paid") is True
    assert store.mark_event_processed("evt_1", "invoice.paid") is False
    assert store.event_seen("evt_1") is True
    assert store.event_seen("evt_2") is False
    store.upsert_subscription(
        "sub_1", email="pro@example.com", customer_id="cus_test123",
        price_id="price_test", status="active", metadata_app="hsi",
    )
    conn = store._connect()
    row = conn.execute("SELECT * FROM subscriptions WHERE stripe_subscription_id='sub_1'").fetchone()
    conn.close()
    assert row["status"] == "active" and row["metadata_app"] == "hsi"


def test_webhook_signature() -> None:
    secret = "whsec_unit_test"
    os.environ["STRIPE_WEBHOOK_SECRET"] = secret
    body = json.dumps({"id": "evt_test", "type": "invoice.paid"}).encode()
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    header = f"t={ts},v1={sig}"
    assert stripe_billing.verify_webhook_signature(body, header)["ok"] is True
    assert stripe_billing.verify_webhook_signature(body, f"t={ts},v1=deadbeef")["ok"] is False
    assert stripe_billing.verify_webhook_signature(body, "")["ok"] is False
    old = int(time.time()) - 1000
    old_sig = hmac.new(secret.encode(), f"{old}.".encode() + body, hashlib.sha256).hexdigest()
    assert stripe_billing.verify_webhook_signature(body, f"t={old},v1={old_sig}")["ok"] is False
    assert stripe_billing.parse_event(body)["id"] == "evt_test"
    del os.environ["STRIPE_WEBHOOK_SECRET"]


def test_price_sets() -> None:
    os.environ["STRIPE_MODE"] = "test"
    assert billing.price_ids()["monthly"] == "price_1Um1TJRtFEp2E97kbBqh6XHm"
    os.environ["STRIPE_MODE"] = "live"
    assert billing.price_ids()["monthly"] == "price_1Uk2bRRtFEp2E97kFB8Q3myZ"
    del os.environ["STRIPE_MODE"]


def main() -> None:
    test_accounts_and_tokens()
    test_quota_and_idempotency()
    test_pro_is_unlimited_and_guest_merge()
    test_event_dedupe_and_subscription()
    test_webhook_signature()
    test_price_sets()
    print("BILLING TESTS PASSED")


if __name__ == "__main__":
    main()
