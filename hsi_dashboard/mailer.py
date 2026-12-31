"""Outbound mail for password-reset links.

No credentials live in this file: SMTP settings come from the ECS environment
file (``/etc/hsi-dashboard/mail.env``) or Streamlit secrets. When the config
is absent, :func:`smtp_ready` is False and callers must fall back to the
contact/admin path instead of pretending the mail was delivered.

Supported settings
------------------
HSI_SMTP_HOST       e.g. smtp.gmail.com
HSI_SMTP_PORT       default 587 (or 465 with HSI_SMTP_SECURITY=ssl)
HSI_SMTP_USER       login user, also the default From address
HSI_SMTP_PASSWORD   app password / API key (never logged)
HSI_SMTP_FROM       optional From override
HSI_SMTP_SECURITY   starttls (default) or ssl
HSI_SMTP_TIMEOUT    seconds, default 10
"""
from __future__ import annotations

import html as html_lib
import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from typing import Tuple

_TEMPLATE_PATH = Path(__file__).resolve().with_name("reset_email.html")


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


def smtp_ready() -> bool:
    """True only when host, user and password are all configured."""
    return bool(_cfg("HSI_SMTP_HOST") and _cfg("HSI_SMTP_USER") and _cfg("HSI_SMTP_PASSWORD"))


def render_reset_email_html(reset_url: str) -> str:
    """Bilingual HTML body matching the other TechLife apps' reset mail."""
    try:
        template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""
    return template.replace("__RESET_URL__", html_lib.escape(reset_url, quote=True))


def send_password_reset_email(
    to_email: str, reset_url: str, subject: str, body: str, html: str = ""
) -> Tuple[bool, str]:
    """Deliver one reset link. Returns ``(ok, reason)``.

    Reasons: ``sent`` / ``not_configured`` / exception class name. Error
    details are reduced to the exception type so credentials or server
    responses never reach the UI or the logs.
    """
    if not smtp_ready():
        return False, "not_configured"
    host = _cfg("HSI_SMTP_HOST")
    user = _cfg("HSI_SMTP_USER")
    password = _cfg("HSI_SMTP_PASSWORD")
    sender = _cfg("HSI_SMTP_FROM") or user
    try:
        port = int(_cfg("HSI_SMTP_PORT", "587"))
        timeout = float(_cfg("HSI_SMTP_TIMEOUT", "10"))
    except (TypeError, ValueError):
        return False, "bad_config"
    security = _cfg("HSI_SMTP_SECURITY", "starttls").lower()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    context = ssl.create_default_context()
    try:
        if security == "ssl":
            server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
        with server:
            server.login(user, password)
            server.send_message(msg)
        return True, "sent"
    except Exception as exc:  # noqa: BLE001 - deliberately reduced for safety
        return False, type(exc).__name__
