"""Configuration glue for quotas, Stripe keys and price ids.

No secrets live in this file: keys come from the ECS environment file
(``/etc/hsi-dashboard/stripe.env``) or Streamlit secrets. Price ids are
public identifiers and are listed here so switching test <-> live needs only
``STRIPE_MODE``.
"""
from __future__ import annotations

import os
from typing import Any, Dict

PRICE_SETS: Dict[str, Dict[str, str]] = {
    "test": {
        "monthly": "price_1Um1TJRtFEp2E97kbBqh6XHm",
        "quarterly": "price_1Um1UVRtFEp2E97ktncrxQRy",
        "yearly": "price_1Um1VaRtFEp2E97kP5YuoA2y",
    },
    "live": {
        "monthly": "price_1Uk2bRRtFEp2E97kFB8Q3myZ",
        "quarterly": "price_1Uk2dERtFEp2E97kT5t6WnFH",
        "yearly": "price_1Uk2dyRtFEp2E97ks5RoCiJA",
    },
}

DEFAULT_BASE_URL = "https://hsi.techlife-suite.com"


def _cfg(key: str, default: str = "") -> str:
    val = os.environ.get(key)
    if val is not None and str(val).strip():
        return str(val).strip()
    try:
        import streamlit as st

        val = st.secrets.get(key, default)
        return str(val).strip() if val is not None else default
    except Exception:
        return default


def stripe_secret_key() -> str:
    return _cfg("STRIPE_SECRET_KEY")


def stripe_webhook_secret() -> str:
    return _cfg("STRIPE_WEBHOOK_SECRET")


def stripe_mode() -> str:
    explicit = _cfg("STRIPE_MODE").lower()
    if explicit in ("test", "live"):
        return explicit
    key = stripe_secret_key()
    if key.startswith("rk_live_") or key.startswith("sk_live_"):
        return "live"
    return "test"


def price_ids() -> Dict[str, str]:
    base = dict(PRICE_SETS[stripe_mode()])
    for label in base:
        override = _cfg(f"STRIPE_PRICE_{label.upper()}")
        if override:
            base[label] = override
    return base


def public_base_url() -> str:
    return _cfg("HSI_PUBLIC_BASE_URL", DEFAULT_BASE_URL).rstrip("/")


def checkout_ready() -> bool:
    return bool(stripe_secret_key())


def billing_config() -> Dict[str, Any]:
    """Diagnostics only. Never render this to end users."""
    return {
        "mode": stripe_mode(),
        "checkout_ready": checkout_ready(),
        "webhook_secret_set": bool(stripe_webhook_secret()),
        "prices": price_ids(),
        "base_url": public_base_url(),
    }
