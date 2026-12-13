"""Reconcile local subscription tiers with Stripe (webhook fallback).

Run on the ECS box (or locally with STRIPE_SECRET_KEY set):
    .venv/bin/python scripts/sync_subscriptions.py

Only subscriptions carrying ``metadata.app == 'hsi'`` are touched, so other
apps on the same Stripe account are never affected. Safe to run repeatedly.
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

# Manual runs on the server do not inherit the systemd EnvironmentFile.
ENV_FILE = "/etc/hsi-dashboard/stripe.env"
if os.path.isfile(ENV_FILE):
    with open(ENV_FILE, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())

from hsi_dashboard import store, stripe_billing  # noqa: E402

_ACTIVE = {"active", "trialing"}
_ENDED = {"canceled", "unpaid", "incomplete_expired", "paused"}


def _email_for(customer_id: str) -> str:
    local = store.account_by_customer(customer_id)
    if local:
        return str(local)
    code, cust = stripe_billing.retrieve_customer(customer_id)
    if code == 200 and isinstance(cust, dict):
        return str(cust.get("email") or "").strip().lower()
    return ""


def main() -> None:
    store.init_db()
    code, payload = stripe_billing.list_subscriptions()
    if code != 200:
        print("ERROR listing subscriptions:", code, (payload.get("error") or {}))
        sys.exit(1)
    subs = payload.get("data") or []
    print("Stripe subscriptions:", len(subs))
    matched = 0
    for sub in subs:
        if not isinstance(sub, dict):
            continue
        meta = sub.get("metadata") or {}
        if str(meta.get("app") or "") != "hsi":
            continue
        customer = sub.get("customer")
        customer_id = str(customer.get("id") if isinstance(customer, dict) else customer or "")
        sub_id = str(sub.get("id") or "")
        status = str(sub.get("status") or "")
        email = _email_for(customer_id)
        items = (sub.get("items") or {}).get("data") or []
        price_id = ""
        if items and isinstance(items[0], dict):
            price_id = str((items[0].get("price") or {}).get("id", ""))
        if not email:
            print(f"  SKIP {sub_id}: no email for customer {customer_id[:12]}")
            continue
        if not store.get_account(email):
            print(f"  SKIP {sub_id}: no local account for {email}")
            continue
        if customer_id:
            store.link_customer(email, customer_id)
        if status in _ACTIVE:
            store.set_pro(email, customer_id, price_id)
        elif status in _ENDED:
            store.set_free(email)
        store.upsert_subscription(
            sub_id, email=email, customer_id=customer_id, price_id=price_id,
            status=status, metadata_app="hsi",
        )
        matched += 1
        print(f"  OK {sub_id} status={status} email={email[:4]}*** price={price_id[-10:]}")
    print(f"Reconciled {matched} hsi subscription(s)")


if __name__ == "__main__":
    main()
