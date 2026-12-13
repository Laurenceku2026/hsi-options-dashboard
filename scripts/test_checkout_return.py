"""Tests for the paid-Checkout return: auto sign-in and immediate entitlement.

Run from anywhere:
    .venv/Scripts/python.exe scripts/test_checkout_return.py
"""
from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"
os.environ["HSI_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test_billing.sqlite3")

import streamlit as st  # noqa: E402
from hsi_dashboard import account_ui, store, stripe_billing  # noqa: E402

EMAIL = "laurence_ku2002@yahoo.com.hk"
SID = "cs_test_return_flow"
CUST = "cus_test_return"
SUB = "sub_test_return"
PRICE = "price_1Um1TJRtFEp2E97kbBqh6XHm"


class _FakeStripe:
    def __init__(self, paid: bool = True):
        self.paid = paid
        self.session_calls = 0
        self.sub_calls = 0

    def retrieve_checkout_session(self, _sid, **kwargs):
        self.session_calls += 1
        return 200, {
            "id": SID, "mode": "subscription", "status": "complete",
            "payment_status": "paid" if self.paid else "unpaid",
            "customer_email": EMAIL, "client_reference_id": EMAIL,
            "customer": CUST, "subscription": SUB,
            "metadata": {"app": "hsi"},
        }

    def retrieve_subscription(self, _sid):
        self.sub_calls += 1
        return 200, {
            "id": SUB, "status": "active", "customer": CUST,
            "items": {"data": [{"price": {"id": PRICE}}]},
            "metadata": {"app": "hsi"}, "current_period_end": 1797131164,
        }


def _install(fake, sign_in_log):
    stripe_billing.retrieve_checkout_session = fake.retrieve_checkout_session
    stripe_billing.retrieve_subscription = fake.retrieve_subscription
    account_ui._sign_in = lambda email, **kwargs: sign_in_log.append(email)
    st.query_params = {"upgrade": "success", "session_id": SID}


def test_display_name():
    assert account_ui._display_name(EMAIL) == "Laurence_ku2002"
    assert account_ui._display_name("abc@x.com") == "Abc"
    assert account_ui._display_name(None) == account_ui.t("acct_guest")
    print("RESULT display name: Laurence_ku2002 (local part, capitalised)")


def main() -> None:
    store.init_db()
    test_display_name()
    ok, _ = store.create_user(EMAIL, "password123")
    assert ok
    assert store.quota_status(EMAIL)["remaining"] == 30, "starts free"

    fake, signed_in = _FakeStripe(), []
    _install(fake, signed_in)
    account_ui.handle_checkout_return()
    assert signed_in == [EMAIL], signed_in
    assert fake.session_calls == 1 and fake.sub_calls == 1
    assert store.quota_status(EMAIL)["unlimited"], "should be pro immediately"
    rec = store.get_account(EMAIL)
    assert rec["subscription_tier"] == "pro" and rec["stripe_customer_id"] == CUST
    assert store.account_by_customer(CUST) == EMAIL
    assert not getattr(st, "query_params", {}).get("session_id"), "URL markers cleared"
    assert store.event_seen("checkout_return:" + SID)
    print("RESULT paid return: auto sign-in + pro + customer link + subscription row")

    # Replay of the same session must not sign in or call Stripe again.
    st.query_params = {"upgrade": "success", "session_id": SID}
    account_ui.handle_checkout_return()
    assert signed_in == [EMAIL] and fake.session_calls == 1, "dedupe failed"
    print("RESULT replay: deduped, no extra Stripe calls")

    # Unpaid session must not grant anything.
    fake2, signed2 = _FakeStripe(paid=False), []
    _install(fake2, signed2)
    st.query_params["session_id"] = "cs_test_unpaid"
    fake2.retrieve_checkout_session = lambda _s, **kwargs: (200, {
        "id": "cs_test_unpaid", "mode": "subscription", "status": "complete",
        "payment_status": "unpaid", "customer_email": "other@example.com",
        "customer": "cus_other", "subscription": "sub_other", "metadata": {"app": "hsi"},
    })
    account_ui.handle_checkout_return()
    assert not signed2 and not store.get_account("other@example.com")
    print("RESULT unpaid session: ignored")
    print("CHECKOUT RETURN TESTS PASSED")


if __name__ == "__main__":
    main()
