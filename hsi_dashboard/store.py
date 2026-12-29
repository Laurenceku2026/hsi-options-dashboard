"""ECS-local SQLite store for accounts, quotas and Stripe subscription state.

Design notes
------------
* One SQLite file on the ECS disk (``data/hsi_billing.sqlite3`` by default,
  overridable with ``HSI_DB_PATH``). No external identity provider, no new
  service dependency for the Streamlit process itself.
* Passwords are PBKDF2-HMAC-SHA256; sessions are HMAC-signed tokens whose
  payload embeds a short prefix of the password hash, so a password change
  invalidates every outstanding session.
* Quota charging is a single ``BEGIN IMMEDIATE`` transaction with a unique
  ``dedupe_key``: Streamlit reruns / double clicks never double-charge, and
  a failed action can be rolled back with :func:`refund`.
* ``processed_events`` gives webhook handlers at-most-once semantics keyed by
  Stripe ``event.id``.

The module is deliberately free of Streamlit imports so it can be unit tested
and shared with the standalone webhook service.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = Path(os.environ.get("HSI_DB_PATH", str(DATA_DIR / "hsi_billing.sqlite3")))
SECRET_PATH = Path(
    os.environ.get("HSI_AUTH_SECRET_FILE", str(DATA_DIR / ".auth_secret"))
)

FREE_QUOTA = 30
_PBKDF2_ITERATIONS = 260_000
_SALT_BYTES = 16
_DKLEN = 32
_TOKEN_TTL = 12 * 60 * 60
_COOKIE_NAME = "hsi_auth"
_GUEST_COOKIE = "hsi_guest"

# Billable actions. Everything else on the dashboard stays public; the
# member-only backtest is charged like the live-board actions.
ACTION_KEYS = ("manual_refresh", "excel_export", "ai_insight", "backtest")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    email                TEXT PRIMARY KEY,
    password_salt        TEXT NOT NULL,
    password_hash        TEXT NOT NULL,
    iterations           INTEGER NOT NULL,
    role                 TEXT NOT NULL DEFAULT 'viewer',
    active               INTEGER NOT NULL DEFAULT 1,
    created_at           TEXT NOT NULL,
    last_login           TEXT,
    stripe_customer_id   TEXT,
    subscription_tier    TEXT NOT NULL DEFAULT 'free',
    subscription_expires_at TEXT,
    free_used            INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS usage_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    actor        TEXT NOT NULL,
    action_key   TEXT NOT NULL,
    dedupe_key   TEXT NOT NULL UNIQUE,
    charged      INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_actor ON usage_events(actor, charged);
CREATE TABLE IF NOT EXISTS subscriptions (
    stripe_subscription_id TEXT PRIMARY KEY,
    email                  TEXT,
    stripe_customer_id     TEXT,
    price_id               TEXT,
    status                 TEXT,
    current_period_end     TEXT,
    metadata_app           TEXT,
    updated_at             TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sub_customer ON subscriptions(stripe_customer_id);
CREATE TABLE IF NOT EXISTS processed_events (
    event_id     TEXT PRIMARY KEY,
    event_type   TEXT,
    processed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_history (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    email     TEXT NOT NULL,
    login_at  TEXT NOT NULL,
    source    TEXT NOT NULL DEFAULT 'password'
);
CREATE INDEX IF NOT EXISTS idx_login_email ON login_history(email, id DESC);
CREATE TABLE IF NOT EXISTS password_reset_tokens (
    token_hash  TEXT PRIMARY KEY,
    email       TEXT NOT NULL,
    expires_at  INTEGER NOT NULL,
    created_at  INTEGER NOT NULL,
    used_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_reset_email ON password_reset_tokens(email, created_at DESC);
"""


def _now_hk() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y-%m-%d %H:%M %Z")


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    """Idempotent schema creation; also used by the webhook service."""
    conn = _connect()
    try:
        conn.executescript(_SCHEMA)
    finally:
        conn.close()
    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Secrets, passwords, tokens
# --------------------------------------------------------------------------
def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def server_secret() -> bytes:
    env = os.environ.get("HSI_AUTH_SECRET")
    if env:
        return env.encode("utf-8")
    try:
        import streamlit as st

        val = st.secrets.get("AUTH_SECRET_KEY")
        if val:
            return str(val).encode("utf-8")
    except Exception:
        pass
    if SECRET_PATH.exists():
        return SECRET_PATH.read_bytes().strip()
    raw = secrets.token_bytes(32)
    SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    SECRET_PATH.write_bytes(raw)
    try:
        os.chmod(SECRET_PATH, 0o600)
    except OSError:
        pass
    return raw


def hash_password(password: str, salt: Optional[bytes] = None) -> Dict[str, Any]:
    salt = salt or secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS, dklen=_DKLEN
    )
    return {"salt": salt.hex(), "hash": digest.hex(), "iterations": _PBKDF2_ITERATIONS}


def verify_password(password: str, rec: Dict[str, Any]) -> bool:
    try:
        # Accept both the hash_password() shape and a raw sqlite3 users row.
        salt = bytes.fromhex(rec.get("salt") or rec.get("password_salt") or "")
        expected = bytes.fromhex(rec.get("hash") or rec.get("password_hash") or "")
        iterations = int(rec.get("iterations", _PBKDF2_ITERATIONS))
    except (KeyError, ValueError, TypeError):
        return False
    got = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations, dklen=len(expected)
    )
    return hmac.compare_digest(got, expected)


def _valid_email(email: str) -> bool:
    email = (email or "").strip().lower()
    if not (3 <= len(email) <= 254):
        return False
    if email.count("@") != 1:
        return False
    local, domain = email.rsplit("@", 1)
    if not local or not domain or "." not in domain:
        return False
    return all(ch.isalnum() or ch in "._+-@" for ch in email)


def create_user(email: str, password: str, *, min_length: int = 8) -> Tuple[bool, str]:
    """Create an account. Public sign-up keeps the 8-char minimum; the admin
    console may pass ``min_length=6`` to allow its short preset password."""
    email = (email or "").strip().lower()
    if not _valid_email(email):
        return False, "bad_email"
    if len(password or "") < max(1, int(min_length)):
        return False, "short_password"
    rec = hash_password(password)
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        exists = conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone()
        if exists:
            conn.execute("ROLLBACK")
            return False, "exists"
        conn.execute(
            "INSERT INTO users (email,password_salt,password_hash,iterations,created_at)"
            " VALUES (?,?,?,?,?)",
            (email, rec["salt"], rec["hash"], rec["iterations"], _now_hk()),
        )
        conn.execute("COMMIT")
        return True, "created"
    except sqlite3.Error as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False, f"db_error:{exc}"
    finally:
        conn.close()


def authenticate(email: str, password: str) -> Tuple[bool, str]:
    email = (email or "").strip().lower()
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    finally:
        conn.close()
    if row is None:
        # Constant-ish work so a missing account is not trivially distinguishable.
        hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), b"\x00" * _SALT_BYTES,
            _PBKDF2_ITERATIONS, dklen=_DKLEN,
        )
        return False, "invalid"
    if not row["active"]:
        return False, "disabled"
    if not verify_password(password, dict(row)):
        return False, "invalid"
    conn = _connect()
    try:
        conn.execute("UPDATE users SET last_login=? WHERE email=?", (_now_hk(), email))
    finally:
        conn.close()
    return True, "ok"


def get_account(email: str) -> Optional[Dict[str, Any]]:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def make_token(email: str, ttl: int = _TOKEN_TTL) -> str:
    rec = get_account(email) or {}
    payload = {
        "u": email,
        "exp": int(time.time()) + ttl,
        "n": secrets.token_hex(8),
        "v": str(rec.get("password_hash", ""))[:16],
    }
    body = _b64u_encode(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(server_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(token: str) -> Optional[str]:
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    expected = hmac.new(server_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64u_decode(body).decode("utf-8"))
        email = str(payload["u"])
        exp = int(payload["exp"])
        prefix = str(payload.get("v", ""))
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None
    if exp < int(time.time()):
        return None
    rec = get_account(email)
    if not rec or not rec["active"]:
        return None
    if prefix != str(rec.get("password_hash", ""))[:16]:
        return None
    return email


# --------------------------------------------------------------------------
# Actor identity and quota
# --------------------------------------------------------------------------
def actor_key(email: Optional[str], guest_id: Optional[str]) -> str:
    """Logged-in users are keyed by email; visitors by a stable guest id."""
    if email:
        return email.strip().lower()
    gid = (guest_id or "unknown").strip()
    return f"guest:{gid}"


def _free_used(conn: sqlite3.Connection, actor: str) -> int:
    if not actor.startswith("guest:"):
        row = conn.execute("SELECT free_used FROM users WHERE email=?", (actor,)).fetchone()
        return int(row["free_used"]) if row else 0
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM usage_events WHERE actor=? AND charged=1", (actor,)
    ).fetchone()
    return int(row["n"])


def _is_pro(conn: sqlite3.Connection, actor: str) -> bool:
    if actor.startswith("guest:"):
        return False
    row = conn.execute(
        "SELECT subscription_tier FROM users WHERE email=?", (actor,)
    ).fetchone()
    return bool(row and row["subscription_tier"] == "pro")


def pro_owners() -> list:
    """All paid accounts, used to gate server-side live simulator runs."""
    conn = _connect()
    try:
        return [str(r["email"]).strip().lower() for r in conn.execute(
            "SELECT email FROM users WHERE subscription_tier='pro'"
        )]
    finally:
        conn.close()


def quota_status(actor: str) -> Dict[str, Any]:
    """Current account state. Never exposes internal rules to the UI layer."""
    conn = _connect()
    try:
        pro = _is_pro(conn, actor)
        used = _free_used(conn, actor)
    finally:
        conn.close()
    return {
        "actor": actor,
        "pro": pro,
        "used": used,
        "remaining": None if pro else max(0, FREE_QUOTA - used),
        "unlimited": pro,
    }


def consume(actor: str, action_key: str, dedupe_key: str) -> Tuple[bool, str, Dict[str, Any]]:
    """Charge one action atomically. Returns (allowed, reason, status).

    ``dedupe_key`` must be stable across Streamlit reruns for the same user
    action (e.g. a nonce stored in session_state). A repeated key is a no-op
    that returns allowed=True, so retries never double-charge.
    """
    if action_key not in ACTION_KEYS:
        return False, "bad_action", quota_status(actor)
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        prior = conn.execute(
            "SELECT actor, charged FROM usage_events WHERE dedupe_key=?", (dedupe_key,)
        ).fetchone()
        if prior:
            conn.execute("COMMIT")
            if prior["actor"] != actor:
                return False, "dedupe_conflict", quota_status(actor)
            return True, "already_charged", quota_status(actor)

        pro = _is_pro(conn, actor)
        if not pro and _free_used(conn, actor) >= FREE_QUOTA:
            conn.execute("ROLLBACK")
            return False, "quota_exhausted", quota_status(actor)

        conn.execute(
            "INSERT INTO usage_events (actor,action_key,dedupe_key,charged,created_at)"
            " VALUES (?,?,?,?,?)",
            (actor, action_key, dedupe_key, 0 if pro else 1, _now_hk()),
        )
        if not pro and not actor.startswith("guest:"):
            conn.execute("UPDATE users SET free_used=free_used+1 WHERE email=?", (actor,))
        conn.execute("COMMIT")
        return True, "charged", quota_status(actor)
    except sqlite3.Error as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False, f"db_error:{exc}", quota_status(actor)
    finally:
        conn.close()


def refund(actor: str, dedupe_key: str) -> bool:
    """Roll back a charge when the underlying action failed."""
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT actor, charged FROM usage_events WHERE dedupe_key=?", (dedupe_key,)
        ).fetchone()
        if not row or row["actor"] != actor:
            conn.execute("ROLLBACK")
            return False
        conn.execute("DELETE FROM usage_events WHERE dedupe_key=?", (dedupe_key,))
        if row["charged"] and not actor.startswith("guest:"):
            conn.execute(
                "UPDATE users SET free_used=MAX(0, free_used-1) WHERE email=?", (actor,)
            )
        conn.execute("COMMIT")
        return True
    except sqlite3.Error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False
    finally:
        conn.close()


def merge_guest_usage(guest_id: str, email: str) -> int:
    """Fold a visitor's charges into a freshly signed-in account (capped)."""
    if not email:
        return 0
    actor_guest = actor_key(None, guest_id)
    conn = _connect()
    moved = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        account = conn.execute("SELECT free_used FROM users WHERE email=?", (email,)).fetchone()
        if not account:
            conn.execute("ROLLBACK")
            return 0
        room = max(0, FREE_QUOTA - int(account["free_used"]))
        rows = conn.execute(
            "SELECT id FROM usage_events WHERE actor=? AND charged=1 ORDER BY id LIMIT ?",
            (actor_guest, room),
        ).fetchall()
        for row in rows:
            conn.execute("UPDATE usage_events SET actor=? WHERE id=?", (email, row["id"]))
            moved += 1
        if moved:
            conn.execute("UPDATE users SET free_used=free_used+? WHERE email=?", (moved, email))
        conn.execute("COMMIT")
    except sqlite3.Error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
    finally:
        conn.close()
    return moved


# --------------------------------------------------------------------------
# Subscription state (written by the webhook service)
# --------------------------------------------------------------------------
def set_pro(email: str, stripe_customer_id: str = "", price_id: str = "") -> bool:
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE users SET subscription_tier='pro', stripe_customer_id=COALESCE(?, stripe_customer_id)"
            " WHERE email=?",
            (stripe_customer_id or None, email),
        )
        if conn.total_changes == 0:
            conn.execute("ROLLBACK")
            return False
        conn.execute("COMMIT")
        return True
    except sqlite3.Error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False
    finally:
        conn.close()


def set_free(email: str) -> bool:
    conn = _connect()
    try:
        conn.execute("UPDATE users SET subscription_tier='free' WHERE email=?", (email,))
        return True
    finally:
        conn.close()


def account_by_customer(customer_id: str) -> Optional[str]:
    if not customer_id:
        return None
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT email FROM users WHERE stripe_customer_id=?", (customer_id,)
        ).fetchone()
        return str(row["email"]) if row else None
    finally:
        conn.close()


def link_customer(email: str, customer_id: str) -> None:
    conn = _connect()
    try:
        conn.execute(
            "UPDATE users SET stripe_customer_id=? WHERE email=?", (customer_id, email)
        )
    finally:
        conn.close()


def upsert_subscription(
    sub_id: str,
    *,
    email: str = "",
    customer_id: str = "",
    price_id: str = "",
    status: str = "",
    current_period_end: str = "",
    metadata_app: str = "",
) -> None:
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO subscriptions"
            " (stripe_subscription_id,email,stripe_customer_id,price_id,status,"
            "  current_period_end,metadata_app,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(stripe_subscription_id) DO UPDATE SET"
            " email=COALESCE(NULLIF(excluded.email,''), subscriptions.email),"
            " stripe_customer_id=COALESCE(NULLIF(excluded.stripe_customer_id,''), subscriptions.stripe_customer_id),"
            " price_id=COALESCE(NULLIF(excluded.price_id,''), subscriptions.price_id),"
            " status=excluded.status,"
            " current_period_end=excluded.current_period_end,"
            " metadata_app=excluded.metadata_app,"
            " updated_at=excluded.updated_at",
            (sub_id, email, customer_id, price_id, status, current_period_end,
             metadata_app, _now_hk()),
        )
    finally:
        conn.close()


def event_seen(event_id: str) -> bool:
    conn = _connect()
    try:
        return conn.execute(
            "SELECT 1 FROM processed_events WHERE event_id=?", (event_id,)
        ).fetchone() is not None
    finally:
        conn.close()


def mark_event_processed(event_id: str, event_type: str = "") -> bool:
    """True when this event was not seen before (at-most-once delivery)."""
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO processed_events (event_id,event_type,processed_at)"
            " VALUES (?,?,?)",
            (event_id, event_type, _now_hk()),
        )
        return cur.rowcount > 0
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Admin console: sign-in history and account management
# --------------------------------------------------------------------------
def record_login(email: str, source: str = "password") -> None:
    """Append one successful sign-in and refresh the denormalised timestamp.

    Called from the single sign-in funnel, so registration, password login
    and the post-payment auto sign-in are all captured. Restoring an existing
    session token is deliberately NOT recorded as a new login.
    """
    email = (email or "").strip().lower()
    if not email:
        return
    now = _now_hk()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO login_history (email,login_at,source) VALUES (?,?,?)",
            (email, now, str(source or "password")),
        )
        conn.execute("UPDATE users SET last_login=? WHERE email=?", (now, email))
        conn.execute("COMMIT")
    except sqlite3.Error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
    finally:
        conn.close()


def recent_logins(email: str, limit: int = 5) -> List[str]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT login_at FROM login_history WHERE email=? ORDER BY id DESC LIMIT ?",
            ((email or "").strip().lower(), max(1, int(limit))),
        ).fetchall()
        return [str(r["login_at"]) for r in rows]
    finally:
        conn.close()


def list_accounts() -> List[Dict[str, Any]]:
    """Admin table: one row per account, including the last five sign-ins."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at, email").fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            rec = dict(row)
            email = str(rec.get("email") or "")
            used = int(rec.get("free_used") or 0)
            pro = str(rec.get("subscription_tier") or "free") == "pro"
            logins = conn.execute(
                "SELECT login_at FROM login_history WHERE email=? ORDER BY id DESC LIMIT 5",
                (email,),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS n FROM login_history WHERE email=?", (email,)
            ).fetchone()
            out.append(
                {
                    "email": email,
                    "role": str(rec.get("role") or "viewer"),
                    "active": bool(rec.get("active", 1)),
                    "tier": "pro" if pro else "free",
                    "stripe_customer_id": str(rec.get("stripe_customer_id") or ""),
                    "created_at": str(rec.get("created_at") or ""),
                    "last_login": str(rec.get("last_login") or ""),
                    "used": used,
                    "remaining": None if pro else max(0, FREE_QUOTA - used),
                    "login_count": int(total["n"]) if total else 0,
                    "recent_logins": [str(x["login_at"]) for x in logins],
                }
            )
        return out
    finally:
        conn.close()


def list_guest_activity(limit: int = 500) -> List[Dict[str, Any]]:
    """Admin table: anonymous visitor usage grouped by guest id.

    Guests have no account row; their charges live in ``usage_events`` under
    ``guest:<id>`` (id stored in the browser cookie ``hsi_guest``).
    """
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT actor,"
            " SUM(CASE WHEN charged=1 THEN 1 ELSE 0 END) AS used,"
            " SUM(CASE WHEN charged=1 AND action_key='manual_refresh' THEN 1 ELSE 0 END) AS manual_refresh,"
            " SUM(CASE WHEN charged=1 AND action_key='excel_export' THEN 1 ELSE 0 END) AS excel_export,"
            " SUM(CASE WHEN charged=1 AND action_key='ai_insight' THEN 1 ELSE 0 END) AS ai_insight,"
            " SUM(CASE WHEN charged=1 AND action_key='backtest' THEN 1 ELSE 0 END) AS backtest,"
            " MIN(created_at) AS first_seen, MAX(created_at) AS last_seen,"
            " MAX(id) AS last_id"
            " FROM usage_events WHERE actor LIKE 'guest:%'"
            " GROUP BY actor ORDER BY last_id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()
    out: List[Dict[str, Any]] = []
    for row in rows:
        used = int(row["used"] or 0)
        out.append(
            {
                "guest_id": str(row["actor"])[len("guest:"):],
                "used": used,
                "remaining": max(0, FREE_QUOTA - used),
                "manual_refresh": int(row["manual_refresh"] or 0),
                "excel_export": int(row["excel_export"] or 0),
                "ai_insight": int(row["ai_insight"] or 0),
                "backtest": int(row["backtest"] or 0),
                "first_seen": str(row["first_seen"] or ""),
                "last_seen": str(row["last_seen"] or ""),
            }
        )
    return out


def admin_create_user(email: str, password: str, tier: str = "free") -> Tuple[bool, str]:
    """Admin-created account: short preset passwords are allowed (>= 6)."""
    ok, reason = create_user(email, password, min_length=6)
    if not ok:
        return ok, reason
    if tier == "pro":
        set_pro((email or "").strip().lower())
    return True, "created"


def admin_set_password(
    email: str, password: str, *, min_length: int = 6
) -> Tuple[bool, str]:
    """Rotate a password; existing session tokens become invalid automatically
    because they embed a prefix of the old password hash."""
    email = (email or "").strip().lower()
    if len(password or "") < max(1, int(min_length)):
        return False, "short_password"
    rec = hash_password(password)
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE users SET password_salt=?,password_hash=?,iterations=? WHERE email=?",
            (rec["salt"], rec["hash"], rec["iterations"], email),
        )
        if cur.rowcount == 0:
            conn.execute("ROLLBACK")
            return False, "no_user"
        conn.execute("COMMIT")
        return True, "changed"
    except sqlite3.Error as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False, f"db_error:{exc}"
    finally:
        conn.close()


def change_password(
    email: str, old_password: str, new_password: str, *, min_length: int = 8
) -> Tuple[bool, str]:
    """Self-service password change for a signed-in account.

    The current password must match before the hash is rotated. Tokens embed a
    prefix of the password hash, so sessions issued before the change stop
    verifying; the caller should immediately issue a fresh token for this
    browser session.
    """
    email = (email or "").strip().lower()
    if len(new_password or "") < max(1, int(min_length)):
        return False, "short_password"
    rec = get_account(email)
    if not rec or not rec["active"]:
        return False, "no_user"
    if not verify_password(old_password or "", rec):
        return False, "wrong_old_password"
    return admin_set_password(email, new_password, min_length=min_length)


def admin_set_active(email: str, active: bool) -> bool:
    conn = _connect()
    try:
        cur = conn.execute(
            "UPDATE users SET active=? WHERE email=?",
            (1 if active else 0, (email or "").strip().lower()),
        )
        return cur.rowcount > 0
    finally:
        conn.close()


def admin_set_tier(email: str, tier: str) -> bool:
    if tier not in ("free", "pro"):
        return False
    conn = _connect()
    try:
        cur = conn.execute(
            "UPDATE users SET subscription_tier=? WHERE email=?",
            (tier, (email or "").strip().lower()),
        )
        return cur.rowcount > 0
    finally:
        conn.close()


def admin_reset_usage(email: str) -> bool:
    email = (email or "").strip().lower()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute("UPDATE users SET free_used=0 WHERE email=?", (email,))
        if cur.rowcount == 0:
            conn.execute("ROLLBACK")
            return False
        conn.execute("DELETE FROM usage_events WHERE actor=?", (email,))
        conn.execute("COMMIT")
        return True
    except sqlite3.Error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False
    finally:
        conn.close()


def admin_delete_user(email: str) -> Tuple[bool, str]:
    """Remove a local account and its usage / login / subscription rows.

    Stripe itself is untouched: cancelling a subscription is done in Stripe.
    """
    email = (email or "").strip().lower()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT stripe_customer_id FROM users WHERE email=?", (email,)
        ).fetchone()
        if not row:
            conn.execute("ROLLBACK")
            return False, "no_user"
        customer_id = str(row["stripe_customer_id"] or "")
        conn.execute("DELETE FROM users WHERE email=?", (email,))
        conn.execute("DELETE FROM usage_events WHERE actor=?", (email,))
        conn.execute("DELETE FROM login_history WHERE email=?", (email,))
        conn.execute("DELETE FROM subscriptions WHERE email=?", (email,))
        if customer_id:
            conn.execute(
                "DELETE FROM subscriptions WHERE stripe_customer_id=?", (customer_id,)
            )
        conn.execute("COMMIT")
        return True, "deleted"
    except sqlite3.Error as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False, f"db_error:{exc}"
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Self-service password reset (forgot password)
# --------------------------------------------------------------------------
_RESET_TTL = 30 * 60
_RESET_COOLDOWN = 60
_RESET_MAX_PER_HOUR = 3


def _reset_hash(token: str) -> str:
    """Only the SHA-256 digest of a reset token is ever stored on disk."""
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def request_password_reset(email: str) -> Tuple[str, str]:
    """Issue a one-time reset token, returning ``(token, status)``.

    Statuses: ``ok`` / ``no_user`` / ``disabled`` / ``bad_email`` /
    ``rate_limited`` / ``db_error``. Callers must show the same neutral
    message for ``no_user`` and ``ok`` so the form cannot enumerate accounts.
    Rate limiting is per email and enforced inside the write transaction.
    """
    email = (email or "").strip().lower()
    if not _valid_email(email):
        return "", "bad_email"
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT active FROM users WHERE email=?", (email,)).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return "", "no_user"
        if not row["active"]:
            conn.execute("ROLLBACK")
            return "", "disabled"
        now = int(time.time())
        recent = conn.execute(
            "SELECT COUNT(*) AS n, MAX(created_at) AS last"
            " FROM password_reset_tokens WHERE email=? AND created_at>?",
            (email, now - 3600),
        ).fetchone()
        if int(recent["n"] or 0) >= _RESET_MAX_PER_HOUR:
            conn.execute("ROLLBACK")
            return "", "rate_limited"
        if int(recent["last"] or 0) > now - _RESET_COOLDOWN:
            conn.execute("ROLLBACK")
            return "", "rate_limited"
        # Housekeeping: expired rows can never be redeemed, so they are cheap
        # to drop here instead of needing a separate timer.
        conn.execute("DELETE FROM password_reset_tokens WHERE expires_at<?", (now,))
        token = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO password_reset_tokens"
            " (token_hash,email,expires_at,created_at) VALUES (?,?,?,?)",
            (_reset_hash(token), email, now + _RESET_TTL, now),
        )
        conn.execute("COMMIT")
        return token, "ok"
    except sqlite3.Error as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return "", f"db_error:{exc}"
    finally:
        conn.close()


def peek_password_reset(token: str) -> Optional[str]:
    """Return the account email when ``token`` is still redeemable."""
    if not token:
        return None
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT email,expires_at,used_at FROM password_reset_tokens"
            " WHERE token_hash=?",
            (_reset_hash(token),),
        ).fetchone()
    finally:
        conn.close()
    if not row or row["used_at"] or int(row["expires_at"]) < int(time.time()):
        return None
    email = str(row["email"])
    rec = get_account(email)
    return email if rec and rec["active"] else None


def redeem_password_reset(
    token: str, new_password: str, *, min_length: int = 8
) -> Tuple[bool, str]:
    """Atomically verify the token, rotate the password and burn the token.

    Session tokens embed a prefix of the password hash, so every existing
    session (other devices included) stops verifying once the hash changes.
    Statuses: ``ok`` / ``invalid`` / ``used`` / ``expired`` / ``no_user`` /
    ``short_password`` / ``db_error``.
    """
    if len(new_password or "") < max(1, int(min_length)):
        return False, "short_password"
    th = _reset_hash(token or "")
    rec_hash = hash_password(new_password)
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT email,expires_at,used_at FROM password_reset_tokens"
            " WHERE token_hash=?",
            (th,),
        ).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return False, "invalid"
        if row["used_at"]:
            conn.execute("ROLLBACK")
            return False, "used"
        if int(row["expires_at"]) < int(time.time()):
            conn.execute("ROLLBACK")
            return False, "expired"
        email = str(row["email"])
        user = conn.execute("SELECT active FROM users WHERE email=?", (email,)).fetchone()
        if not user or not user["active"]:
            conn.execute("ROLLBACK")
            return False, "no_user"
        conn.execute(
            "UPDATE users SET password_salt=?,password_hash=?,iterations=? WHERE email=?",
            (rec_hash["salt"], rec_hash["hash"], rec_hash["iterations"], email),
        )
        # Burn this token and every other outstanding token for the account so
        # an older link cannot be replayed after a successful reset.
        conn.execute(
            "UPDATE password_reset_tokens SET used_at=? WHERE email=? AND used_at IS NULL",
            (_now_hk(), email),
        )
        conn.execute("COMMIT")
        return True, "ok"
    except sqlite3.Error as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False, f"db_error:{exc}"
    finally:
        conn.close()
