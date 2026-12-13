"""Standalone Stripe webhook receiver for the HSI dashboard.

Nginx already forwards ``/stripe/webhook`` to 127.0.0.1:4242. This service
verifies the Stripe signature, deduplicates by ``event.id`` and writes
subscription state into the same SQLite database the Streamlit app reads.

Run:  python3 stripe_webhook_service.py
Test: curl -s http://127.0.0.1:4242/health
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hsi_dashboard import store, stripe_billing  # noqa: E402

PORT = int(os.environ.get("HSI_WEBHOOK_PORT", "4242"))
_LOG = logging.getLogger("hsi-stripe-webhook")
_ACTIVE_STATUSES = ("active", "trialing")
_ENDED_STATUSES = ("canceled", "unpaid", "incomplete_expired")


def _ts(value: Any) -> str:
    try:
        return datetime.fromtimestamp(int(value), ZoneInfo("Asia/Hong_Kong")).isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def _email_of(obj: Dict[str, Any], customer_id: str) -> str:
    return str(
        obj.get("customer_email")
        or obj.get("client_reference_id")
        or store.account_by_customer(customer_id)
        or ""
    ).strip().lower()


def _price_of(obj: Dict[str, Any]) -> str:
    try:
        items = obj["items"]["data"]
        if items:
            return str(items[0].get("price", {}).get("id", ""))
    except (KeyError, IndexError, TypeError):
        pass
    try:
        lines = obj["lines"]["data"]
        if lines:
            return str(lines[0].get("price", {}).get("id", ""))
    except (KeyError, IndexError, TypeError):
        pass
    return ""


def handle_event(event: Dict[str, Any]) -> None:
    etype = str(event.get("type", ""))
    obj = (event.get("data") or {}).get("object") or {}
    if not isinstance(obj, dict):
        return
    customer_id = str(obj.get("customer") or "")
    sub_id = str(obj.get("subscription") or obj.get("id") or "")
    email = _email_of(obj, customer_id)

    if etype == "checkout.session.completed":
        if email and customer_id:
            store.link_customer(email, customer_id)
        if sub_id:
            store.upsert_subscription(
                sub_id, email=email, customer_id=customer_id,
                status=str(obj.get("status") or ""),
                metadata_app=str((obj.get("metadata") or {}).get("app", "")),
            )
        _LOG.info("checkout completed customer=%s subscription=%s", customer_id[:8], sub_id[:12])

    elif etype == "invoice.paid":
        if email:
            store.set_pro(email, customer_id, _price_of(obj))
        if sub_id:
            store.upsert_subscription(
                sub_id, email=email, customer_id=customer_id,
                price_id=_price_of(obj), status="active",
                metadata_app="hsi",
            )
        _LOG.info("invoice paid email=%s", email[:4] + "***" if email else "-")

    elif etype == "invoice.payment_failed":
        if sub_id:
            store.upsert_subscription(
                sub_id, email=email, customer_id=customer_id, status="past_due"
            )
        _LOG.warning("invoice payment failed subscription=%s", sub_id[:12])

    elif etype in ("customer.subscription.updated", "customer.subscription.deleted"):
        status = str(obj.get("status") or "")
        if not email:
            email = store.account_by_customer(customer_id) or ""
        if status in _ACTIVE_STATUSES and email:
            store.set_pro(email, customer_id, _price_of(obj))
        elif status in _ENDED_STATUSES or etype.endswith(".deleted"):
            if email:
                store.set_free(email)
            status = status or "canceled"
        if sub_id:
            store.upsert_subscription(
                sub_id, email=email, customer_id=customer_id,
                price_id=_price_of(obj), status=status,
                current_period_end=_ts(obj.get("current_period_end")),
                metadata_app=str((obj.get("metadata") or {}).get("app", "")),
            )
        _LOG.info("subscription %s status=%s", etype.rsplit(".", 1)[-1], status)


class _Handler(BaseHTTPRequestHandler):
    server_version = "hsi-webhook/1.0"

    def _send(self, code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.split("?")[0] == "/health":
            self._send(200, {"ok": True, "service": "hsi-stripe-webhook"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path.split("?")[0] != "/stripe/webhook":
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > 1_000_000:
            self._send(400, {"error": "invalid body length"})
            return
        raw = self.rfile.read(length)
        check = stripe_billing.verify_webhook_signature(
            raw, self.headers.get("Stripe-Signature", "")
        )
        if not check["ok"]:
            _LOG.warning("signature rejected: %s", check["reason"])
            self._send(400, {"error": check["reason"]})
            return
        event = stripe_billing.parse_event(raw)
        event_id = str(event.get("id") or "")
        etype = str(event.get("type") or "")
        if not event_id:
            self._send(400, {"error": "missing event id"})
            return
        if store.event_seen(event_id):
            self._send(200, {"received": True, "duplicate": True})
            return
        try:
            handle_event(event)
        except Exception as exc:  # let Stripe retry
            _LOG.exception("event %s failed: %s", etype, exc)
            self._send(500, {"error": "handler failed"})
            return
        store.mark_event_processed(event_id, etype)
        self._send(200, {"received": True, "type": etype})

    def log_message(self, fmt: str, *args: Any) -> None:
        _LOG.info("%s - %s", self.address_string(), fmt % args)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    store.init_db()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), _Handler)
    _LOG.info("listening on 127.0.0.1:%s", PORT)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
