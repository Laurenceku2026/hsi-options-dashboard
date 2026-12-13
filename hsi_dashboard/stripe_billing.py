"""Minimal Stripe REST client + webhook signature verification.

Uses only the Python standard library so the Streamlit app and the standalone
webhook service need no extra pip package on the ECS box.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Tuple

from hsi_dashboard import billing

_API = "https://api.stripe.com"
_API_VERSION = "2024-06-20"
_SIG_TOLERANCE = 300


def _auth_header(key: str) -> str:
    return "Basic " + base64.b64encode((key + ":").encode()).decode()


def _request(
    method: str, path: str, data: List[Tuple[str, str]] | None = None,
    timeout: int = 25,
) -> Tuple[int, Dict[str, Any]]:
    key = billing.stripe_secret_key()
    if not key:
        return 0, {"error": {"message": "STRIPE_SECRET_KEY not configured"}}
    body = urllib.parse.urlencode(data).encode() if data else None
    headers = {
        "Authorization": _auth_header(key),
        "Stripe-Version": _API_VERSION,
    }
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(_API + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode() or "{}")
        except Exception:
            payload = {}
        return exc.code, payload
    except Exception as exc:  # network failure, timeout
        return 0, {"error": {"message": str(exc)}}


def safe_return_base(return_to: str) -> str:
    """Validate an absolute origin before using it as a Stripe return URL.

    A Host header must never be able to turn ``success_url`` into an open
    redirect, so only the origins this dashboard is actually served from are
    accepted. Live-mode Stripe requires https, so plain-http origins fall back
    to the configured https base there.
    """
    value = (return_to or "").strip().rstrip("/")
    if not value or not value.startswith(("http://", "https://")):
        return ""
    parsed = urllib.parse.urlsplit(value)
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.username:
        return ""
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        return ""
    configured = (
        urllib.parse.urlsplit(billing.public_base_url()).hostname or ""
    ).lower()
    allowed = {configured, "115.29.227.169", "localhost", "127.0.0.1"}
    if not configured:
        allowed.discard("")
    if host not in allowed or not host:
        return ""
    if parsed.scheme == "http" and billing.stripe_mode() == "live":
        # Live Stripe requires https, but falling back to the configured domain
        # is not safe for visitors whose DNS cannot resolve it (e.g. a mobile
        # hotspot). The ECS 443 listener serves the same app on the same IP with
        # no DNS dependency, so upgrade scheme/port but keep the IP as host.
        # Cookies are shared across schemes/ports on one host, so the sign-in
        # state survives the return.
        if host == "115.29.227.169":
            return "https://115.29.227.169"
        return ""
    origin = f"{parsed.scheme}://{host}"
    if port is not None:
        origin += f":{port}"
    return origin


def create_checkout_session(
    email: str, plan: str, return_to: str = ""
) -> Tuple[int, Dict[str, Any]]:
    """Create a subscription Checkout Session; returns (status, payload).

    ``return_to`` is the origin the visitor is currently on. Landing back on
    that same origin avoids a fresh DNS/TLS handshake to another hostname and
    keeps the existing session cookie in scope.
    """
    prices = billing.price_ids()
    if plan not in prices:
        return 0, {"error": {"message": f"unknown plan {plan}"}}
    base = safe_return_base(return_to) or billing.public_base_url()
    data: List[Tuple[str, str]] = [
        ("mode", "subscription"),
        ("line_items[0][price]", prices[plan]),
        ("line_items[0][quantity]", "1"),
        ("success_url", base + "/?upgrade=success&session_id={CHECKOUT_SESSION_ID}"),
        ("cancel_url", base + "/?upgrade=cancel"),
        ("metadata[app]", "hsi"),
        ("subscription_data[metadata][app]", "hsi"),
        ("allow_promotion_codes", "true"),
    ]
    if email:
        data.append(("customer_email", email))
        data.append(("client_reference_id", email))
    return _request("POST", "/v1/checkout/sessions", data)


def create_portal_session(
    customer_id: str, return_to: str = ""
) -> Tuple[int, Dict[str, Any]]:
    if not customer_id:
        return 0, {"error": {"message": "no stripe customer"}}
    base = safe_return_base(return_to) or billing.public_base_url()
    return _request(
        "POST",
        "/v1/billing_portal/sessions",
        [("customer", customer_id), ("return_url", base + "/")],
    )


def retrieve_checkout_session(
    session_id: str, expand_subscription: bool = False, timeout: int = 25
) -> Tuple[int, Dict[str, Any]]:
    """Fetch a Session; ``expand_subscription`` saves a second API round trip."""
    path = "/v1/checkout/sessions/" + urllib.parse.quote(session_id)
    if expand_subscription:
        path += "?" + urllib.parse.urlencode({"expand[]": "subscription"})
    return _request("GET", path, timeout=timeout)


def retrieve_subscription(subscription_id: str) -> Tuple[int, Dict[str, Any]]:
    """Used to reconcile entitlement when a webhook never reaches the server."""
    return _request("GET", "/v1/subscriptions/" + urllib.parse.quote(subscription_id))


def retrieve_customer(customer_id: str) -> Tuple[int, Dict[str, Any]]:
    return _request("GET", "/v1/customers/" + urllib.parse.quote(customer_id))


def list_subscriptions(limit: int = 100) -> Tuple[int, Dict[str, Any]]:
    return _request("GET", f"/v1/subscriptions?limit={limit}&status=all")


def verify_webhook_signature(
    raw_body: bytes, sig_header: str, secret: str = "", tolerance: int = _SIG_TOLERANCE
) -> Dict[str, Any]:
    """Stripe ``Stripe-Signature`` verification (v1 HMAC-SHA256 over ``t.body``)."""
    secret = secret or billing.stripe_webhook_secret()
    if not secret:
        return {"ok": False, "reason": "webhook secret not configured"}
    if not sig_header:
        return {"ok": False, "reason": "missing Stripe-Signature header"}
    timestamp = None
    signatures: List[str] = []
    for part in sig_header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError:
                pass
        elif key == "v1":
            signatures.append(value)
    if timestamp is None or not signatures:
        return {"ok": False, "reason": "malformed signature header"}
    if abs(int(time.time()) - timestamp) > tolerance:
        return {"ok": False, "reason": "timestamp outside tolerance"}
    try:
        text = raw_body.decode("utf-8")
    except UnicodeDecodeError:
        return {"ok": False, "reason": "body is not utf-8"}
    signed = f"{timestamp}.{text}"
    expected = hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, s) for s in signatures):
        return {"ok": False, "reason": "signature mismatch"}
    return {"ok": True, "reason": ""}


def parse_event(raw_body: bytes) -> Dict[str, Any]:
    try:
        payload = json.loads(raw_body.decode("utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}
