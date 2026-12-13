"""Fast paid-Checkout return: same-origin landing, one API call, one script run.

Run: .venv/Scripts/python.exe scripts/test_checkout_fast_return.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_fast_return_")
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

import streamlit as st  # noqa: E402
from hsi_dashboard import account_ui, billing, store, stripe_billing  # noqa: E402

EMAIL = "buyer@example.com"
SID = "cs_test_fast"
SUB = "sub_fast"
CUST = "cus_fast"
PRICE = "price_1Um1TJRtFEp2E97kbBqh6XHm"


def test_origin_from_headers() -> None:
    assert account_ui._origin_from_headers(
        {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "hsi.techlife-suite.com"}
    ) == "https://hsi.techlife-suite.com"
    assert account_ui._origin_from_headers(
        {"Host": "115.29.227.169:8501"}
    ) == "http://115.29.227.169:8501"
    assert account_ui._origin_from_headers(
        {"X-Forwarded-Proto": "https, http", "X-Forwarded-Host": "hsi.techlife-suite.com"}
    ) == "https://hsi.techlife-suite.com"
    assert account_ui._origin_from_headers({}) == ""
    assert account_ui._origin_from_headers(None) == ""
    print("  PASS origin derived from forwarded / plain Host headers")


def test_return_base_whitelist() -> None:
    assert stripe_billing.safe_return_base("https://hsi.techlife-suite.com") == (
        "https://hsi.techlife-suite.com"
    )
    assert stripe_billing.safe_return_base("http://115.29.227.169:8501") == (
        "http://115.29.227.169:8501"
    )
    assert stripe_billing.safe_return_base("https://evil.example.com") == ""
    assert stripe_billing.safe_return_base("https://hsi.techlife-suite.com/steal?x=1") == ""
    assert stripe_billing.safe_return_base("https://evil@hsi.techlife-suite.com") == ""
    assert stripe_billing.safe_return_base("javascript:alert(1)") == ""
    assert stripe_billing.safe_return_base("") == ""

    original = billing.stripe_mode
    billing.stripe_mode = lambda: "live"
    try:
        assert stripe_billing.safe_return_base("http://115.29.227.169:8501") == (
            "https://115.29.227.169"
        )
        assert stripe_billing.safe_return_base("http://115.29.227.169") == (
            "https://115.29.227.169"
        )
        assert stripe_billing.safe_return_base("https://115.29.227.169") == (
            "https://115.29.227.169"
        )
        assert stripe_billing.safe_return_base("http://127.0.0.1:8501") == ""
        assert stripe_billing.safe_return_base("https://hsi.techlife-suite.com") != ""
    finally:
        billing.stripe_mode = original
    print("  PASS return origin whitelisted; live maps IP entry to reachable https")


def test_success_url_lands_on_current_origin() -> None:
    captured: dict = {}
    original = stripe_billing._request

    def fake(method, path, data=None, timeout=25):
        captured.update(method=method, path=path, data=dict(data or []), timeout=timeout)
        return 200, {"url": "https://checkout.stripe.com/c/pay/cs_x", "id": "cs_x"}

    stripe_billing._request = fake
    try:
        code, _ = stripe_billing.create_checkout_session(
            EMAIL, "monthly", return_to="http://115.29.227.169:8501"
        )
        assert code == 200
        assert captured["data"]["success_url"] == (
            "http://115.29.227.169:8501/?upgrade=success"
            "&session_id={CHECKOUT_SESSION_ID}"
        ), captured["data"]["success_url"]
        assert captured["data"]["cancel_url"] == (
            "http://115.29.227.169:8501/?upgrade=cancel"
        )

        stripe_billing.create_checkout_session(
            EMAIL, "monthly", return_to="https://evil.example.com"
        )
        assert captured["data"]["success_url"].startswith(
            "https://hsi.techlife-suite.com/?upgrade=success"
        ), "untrusted origin must fall back to configured https base"
    finally:
        stripe_billing._request = original
    print("  PASS success_url/cancel_url use the visitor's origin, untrusted falls back")


def test_live_ip_entry_uses_reachable_https_return() -> None:
    captured: dict = {}
    original = stripe_billing._request
    original_mode = billing.stripe_mode

    def fake(method, path, data=None, timeout=25):
        captured.update(method=method, path=path, data=dict(data or []))
        return 200, {"url": "https://checkout.stripe.com/c/pay/cs_x", "id": "cs_x"}

    stripe_billing._request = fake
    billing.stripe_mode = lambda: "live"
    try:
        stripe_billing.create_checkout_session(
            EMAIL, "monthly", return_to="http://115.29.227.169:8501"
        )
        assert captured["data"]["success_url"] == (
            "https://115.29.227.169/?upgrade=success"
            "&session_id={CHECKOUT_SESSION_ID}"
        ), captured["data"]["success_url"]
        assert captured["data"]["cancel_url"] == (
            "https://115.29.227.169/?upgrade=cancel"
        )

        stripe_billing.create_portal_session(
            "cus_x", return_to="http://115.29.227.169:8501"
        )
        assert captured["data"]["return_url"] == "https://115.29.227.169/", (
            captured["data"]["return_url"]
        )

        stripe_billing.create_checkout_session(
            EMAIL, "monthly", return_to="https://hsi.techlife-suite.com"
        )
        assert captured["data"]["success_url"].startswith(
            "https://hsi.techlife-suite.com/?upgrade=success"
        ), "visitors on the formal domain must keep that domain"
    finally:
        stripe_billing._request = original
        billing.stripe_mode = original_mode
    print("  PASS live: IP entry returns to https IP; domain entry keeps domain")


def test_retrieve_expands_subscription_in_one_call() -> None:
    captured: dict = {}
    original = stripe_billing._request

    def fake(method, path, data=None, timeout=25):
        captured.update(path=path, timeout=timeout)
        return 200, {"id": SID}

    stripe_billing._request = fake
    try:
        stripe_billing.retrieve_checkout_session(
            SID, expand_subscription=True, timeout=10
        )
        assert "expand%5B%5D=subscription" in captured["path"], captured["path"]
        assert captured["timeout"] == 10
    finally:
        stripe_billing._request = original
    print("  PASS checkout session fetched with expanded subscription and short timeout")


def test_paid_return_needs_one_call_and_no_rerun() -> None:
    store.init_db()
    ok, _ = store.create_user(EMAIL, "password123")
    assert ok

    calls = {"session": 0, "subscription": 0}
    sign_in_log: list = []

    def fake_session(sid, expand_subscription=False, timeout=25):
        calls["session"] += 1
        assert sid == SID and expand_subscription is True and timeout == 10
        return 200, {
            "id": SID, "mode": "subscription", "status": "complete",
            "payment_status": "paid", "customer_email": EMAIL,
            "client_reference_id": EMAIL, "customer": CUST,
            "subscription": {
                "id": SUB, "status": "active", "customer": CUST,
                "items": {"data": [{"price": {"id": PRICE}}]},
                "metadata": {"app": "hsi"}, "current_period_end": 1797131164,
            },
            "metadata": {"app": "hsi"},
        }

    def fake_subscription(_sid):
        calls["subscription"] += 1
        raise AssertionError("expanded session must avoid the second API call")

    orig_session = stripe_billing.retrieve_checkout_session
    orig_sub = stripe_billing.retrieve_subscription
    orig_sign_in = account_ui._sign_in
    stripe_billing.retrieve_checkout_session = fake_session
    stripe_billing.retrieve_subscription = fake_subscription
    account_ui._sign_in = lambda email, **kw: sign_in_log.append((email, kw))
    try:
        st.query_params = {"upgrade": "success", "session_id": SID}
        account_ui.handle_checkout_return()
    finally:
        stripe_billing.retrieve_checkout_session = orig_session
        stripe_billing.retrieve_subscription = orig_sub
        account_ui._sign_in = orig_sign_in

    assert calls == {"session": 1, "subscription": 0}, calls
    assert len(sign_in_log) == 1 and sign_in_log[0][0] == EMAIL
    assert sign_in_log[0][1] == {"rerun": False, "query_param": False}, (
        "paid return must not rerun the script or write a URL token"
    )
    assert store.quota_status(EMAIL)["unlimited"], "pro applies on first render"
    assert not st.query_params.get("session_id"), "URL markers cleared"
    assert store.event_seen("checkout_return:" + SID)
    print("  PASS paid return: 1 API call, no rerun, no URL token, pro on first render")


def main() -> None:
    test_origin_from_headers()
    test_return_base_whitelist()
    test_success_url_lands_on_current_origin()
    test_live_ip_entry_uses_reachable_https_return()
    test_retrieve_expands_subscription_in_one_call()
    test_paid_return_needs_one_call_and_no_rerun()
    print("CHECKOUT FAST RETURN TESTS PASSED")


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
