"""End-to-end test for the standalone Stripe webhook service.

    .venv/Scripts/python.exe scripts/test_webhook_service.py
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi-webhook-test-")
os.environ["HSI_DB_PATH"] = os.path.join(_TMP, "test.sqlite3")
os.environ["HSI_AUTH_SECRET"] = "unit-test-secret"
os.environ["STRIPE_WEBHOOK_SECRET"] = "whsec_local_test"
os.environ["STRIPE_MODE"] = "test"

from hsi_dashboard import store  # noqa: E402
import stripe_webhook_service as svc  # noqa: E402

SECRET = os.environ["STRIPE_WEBHOOK_SECRET"]


def _signed(body: bytes) -> str:
    ts = int(time.time())
    sig = hmac.new(SECRET.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def _post(port: int, event: dict, signed: bool = True):
    body = json.dumps(event).encode()
    headers = {"Content-Type": "application/json"}
    if signed:
        headers["Stripe-Signature"] = _signed(body)
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/stripe/webhook", data=body, headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


def _event(event_id: str, etype: str, obj: dict) -> dict:
    return {"id": event_id, "type": etype, "data": {"object": obj}}


def main() -> None:
    store.init_db()
    assert store.create_user("buyer@example.com", "password-123")[0]
    store.link_customer("buyer@example.com", "cus_localtest")

    server = ThreadingHTTPServer(("127.0.0.1", 0), svc._Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            assert r.status == 200

        paid = _event("evt_local_1", "invoice.paid", {
            "customer": "cus_localtest",
            "subscription": "sub_local_1",
            "customer_email": "buyer@example.com",
            "lines": {"data": [{"price": {"id": "price_test_monthly"}}]},
        })
        code, payload = _post(port, paid)
        assert code == 200 and payload.get("type") == "invoice.paid", (code, payload)
        assert store.get_account("buyer@example.com")["subscription_tier"] == "pro"
        assert store.event_seen("evt_local_1")

        code, payload = _post(port, paid)
        assert code == 200 and payload.get("duplicate") is True, (code, payload)

        code, payload = _post(port, paid, signed=False)
        assert code == 400, (code, payload)

        deleted = _event("evt_local_2", "customer.subscription.deleted", {
            "id": "sub_local_1", "customer": "cus_localtest", "status": "canceled",
            "items": {"data": [{"price": {"id": "price_test_monthly"}}]},
        })
        code, payload = _post(port, deleted)
        assert code == 200, (code, payload)
        assert store.get_account("buyer@example.com")["subscription_tier"] == "free"
        conn = store._connect()
        row = conn.execute(
            "SELECT status, metadata_app FROM subscriptions WHERE stripe_subscription_id='sub_local_1'"
        ).fetchone()
        conn.close()
        assert row["status"] == "canceled", dict(row)
        print("WEBHOOK SERVICE TESTS PASSED")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
