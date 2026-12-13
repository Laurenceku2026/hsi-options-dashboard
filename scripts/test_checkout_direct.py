"""One-click upgrade: the plan dialog CTA itself goes straight to Stripe.

Verifies there is no longer a second "open checkout" click, and that the
Checkout Session URL is prepared (and cached) before the CTA is rendered.

Run: .venv/Scripts/python.exe scripts/test_checkout_direct.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

_TMP = tempfile.mkdtemp(prefix="hsi_checkout_direct_")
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
from streamlit.testing.v1 import AppTest  # noqa: E402
from hsi_dashboard import account_ui, billing, stripe_billing  # noqa: E402

APP = os.path.join(ROOT, "app.py")
URL = "https://checkout.stripe.com/c/pay/cs_test_direct"
EMAIL = "buyer@example.com"


class _FakeStripe:
    def __init__(self) -> None:
        self.calls: list = []
        self.fail = False

    def create(self, email: str, plan: str, return_to: str = ""):
        self.calls.append((email, plan))
        if self.fail:
            return 500, {"error": {"message": "simulated Stripe outage"}}
        return 200, {"url": URL, "id": "cs_test_direct"}


FAKE = _FakeStripe()
stripe_billing.create_checkout_session = FAKE.create


def _clear_cache() -> None:
    st.session_state.pop(account_ui._CHECKOUT_CACHE, None)


def test_prepared_url_is_cached() -> None:
    assert billing.checkout_ready() is True
    _clear_cache()
    assert account_ui._prepare_checkout_session(EMAIL, "monthly") == URL
    assert len(FAKE.calls) == 1
    assert account_ui._prepare_checkout_session(EMAIL, "monthly") == URL
    assert len(FAKE.calls) == 1, "same email + plan must reuse the prepared URL"
    account_ui._prepare_checkout_session(EMAIL, "yearly")
    assert len(FAKE.calls) == 2, "changing plan must prepare a new Session"
    account_ui._prepare_checkout_session("other@example.com", "yearly")
    assert len(FAKE.calls) == 3, "changing account must prepare a new Session"
    FAKE.fail = True
    _clear_cache()
    assert account_ui._prepare_checkout_session(EMAIL, "monthly") is None
    FAKE.fail = False
    assert account_ui._prepare_checkout_session(EMAIL, "monthly") == URL, (
        "a failed attempt must not poison the cache"
    )
    print("  PASS checkout URL prepared once per (email, plan); failure retried")


def _labels(at: AppTest) -> list:
    out = []
    for kind in ("button", "link_button", "markdown", "caption", "text"):
        try:
            for element in at.get(kind):
                for attr in ("label", "value", "body"):
                    value = getattr(element, attr, None)
                    if value:
                        out.append(str(value))
        except Exception:
            pass
    return out


def test_upgrade_dialog_goes_straight_to_checkout() -> None:
    _clear_cache()
    FAKE.calls.clear()
    at = AppTest.from_file(APP, default_timeout=90).run()
    at.session_state["acct_email"] = EMAIL
    at.run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]

    upgrades = [
        b for b in at.get("button")
        if getattr(b, "key", None) == "acct_upgrade_btn"
    ]
    assert upgrades, [str(b.label) for b in at.get("button")]
    upgrades[0].click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]

    labels = _labels(at)
    assert any("前往付款" in s for s in labels), labels
    assert not any("開啟付款頁" in s for s in labels), (
        "the second 'open checkout' click must be gone: %r" % labels
    )
    assert len(FAKE.calls) == 1, (
        "opening the plan dialog should prepare exactly one Session: %r" % FAKE.calls
    )
    print("  PASS plan dialog shows a single direct '前往付款' link, no second click")


def test_checkout_cta_stays_in_same_tab() -> None:
    """The CTA must not open a new tab, or the old tab stays on the dialog."""
    _clear_cache()
    at = AppTest.from_file(APP, default_timeout=90).run()
    at.session_state["acct_email"] = EMAIL
    at.run()
    upgrades = [
        b for b in at.get("button")
        if getattr(b, "key", None) == "acct_upgrade_btn"
    ]
    upgrades[0].click().run()
    assert not [e for e in at.get("link_button")], (
        "st.link_button opens target=_blank and leaves the old tab on the dialog"
    )
    blocks = [
        str(getattr(m, "value", None) or getattr(m, "body", None) or "")
        for m in at.get("markdown")
    ]
    assert any('target="_self"' in b and URL in b for b in blocks), blocks
    assert any("前往付款" in b for b in blocks), blocks
    print("  PASS Checkout CTA navigates in the same tab (no leftover old window)")


def test_failed_session_shows_retry() -> None:
    FAKE.fail = True
    _clear_cache()
    at = AppTest.from_file(APP, default_timeout=90).run()
    at.session_state["acct_email"] = EMAIL
    at.run()
    upgrades = [
        b for b in at.get("button")
        if getattr(b, "key", None) == "acct_upgrade_btn"
    ]
    upgrades[0].click().run()
    labels = _labels(at)
    assert any("重試" in s for s in labels), labels
    assert not any("開啟付款頁" in s for s in labels), labels
    FAKE.fail = False
    print("  PASS Stripe failure shows a retry button, never a stale link")


def main() -> None:
    test_prepared_url_is_cached()
    test_upgrade_dialog_goes_straight_to_checkout()
    test_checkout_cta_stays_in_same_tab()
    test_failed_session_shows_retry()
    print("CHECKOUT DIRECT TESTS PASSED")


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
