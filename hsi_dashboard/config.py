from __future__ import annotations

import os
from pathlib import Path

CONTRACT_MULTIPLIER = 50
UNDERLYING_DEFAULT = "HK.800000"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_PATH = PROJECT_ROOT / "data" / "oi_snapshots.json"

# Three monthly boards: near / next / quarter (strike distance tolerance for resonance).
RESONANCE_STRIKE_TOLERANCE = 250
# Live fetch: only snapshot options within ±N strikes of spot (avoids 300+ codes / board).
CHAIN_STRIKES_PER_SIDE = 34
HSI_STRIKE_STEP = 50.0


def futu_host() -> str:
    try:
        import streamlit as st

        return st.secrets.get("FUTU_HOST", os.environ.get("FUTU_HOST", "127.0.0.1"))
    except Exception:
        return os.environ.get("FUTU_HOST", "127.0.0.1")


def futu_port() -> int:
    try:
        import streamlit as st

        return int(st.secrets.get("FUTU_PORT", os.environ.get("FUTU_PORT", 11111)))
    except Exception:
        return int(os.environ.get("FUTU_PORT", 11111))


def underlying_code() -> str:
    try:
        import streamlit as st

        return st.secrets.get("UNDERLYING_CODE", os.environ.get("UNDERLYING_CODE", UNDERLYING_DEFAULT))
    except Exception:
        return os.environ.get("UNDERLYING_CODE", UNDERLYING_DEFAULT)


def use_mock_default() -> bool:
    # An explicit environment variable wins over secrets.toml, so smoke tests
    # can force demo data even on a live ECS box whose secrets point at OpenD.
    env = os.environ.get("USE_MOCK_DATA")
    if env is not None:
        return env.strip().lower() in ("1", "true", "yes")
    try:
        import streamlit as st

        return bool(st.secrets.get("USE_MOCK_DATA", False))
    except Exception:
        return False


def opend_connect_timeout() -> int:
    try:
        import streamlit as st

        return int(st.secrets.get("OPEND_CONNECT_TIMEOUT", 180))
    except Exception:
        return int(os.environ.get("OPEND_CONNECT_TIMEOUT", 180))


def live_opend_enabled() -> bool:
    """
    Live Futu OpenD fetch. Must be false on share.streamlit.app (cannot reach your ECS OpenD;
    Futu also restricts public-cloud OpenD). True for local run + SSH tunnel, or Streamlit on same ECS.
    """
    env = os.environ.get("ENABLE_LIVE_OPEND")
    if env is not None:
        return env.strip().lower() in ("1", "true", "yes")
    try:
        import streamlit as st

        return bool(st.secrets.get("ENABLE_LIVE_OPEND", True))
    except Exception:
        return os.environ.get("ENABLE_LIVE_OPEND", "true").lower() in ("1", "true", "yes")


def effective_use_mock() -> bool:
    if use_mock_default():
        return True
    if not live_opend_enabled():
        return True
    return False


def _secret_str(key: str, default: str = "") -> str:
    try:
        import streamlit as st

        val = st.secrets.get(key, os.environ.get(key, default))
        return str(val).strip() if val is not None else default
    except Exception:
        return str(os.environ.get(key, default)).strip()


def deepseek_api_key() -> str:
    return _secret_str("DEEPSEEK_API_KEY", "")


def deepseek_base_url() -> str:
    return _secret_str("DEEPSEEK_BASE_URL", "https://api.deepseek.com") or "https://api.deepseek.com"


def deepseek_model() -> str:
    return _secret_str("DEEPSEEK_MODEL", "deepseek-v4-flash") or "deepseek-v4-flash"


def ai_insight_enabled() -> bool:
    """True when feature flag on and API key present."""
    flag = _secret_str("ENABLE_AI_INSIGHT", "true").lower()
    if flag in ("0", "false", "no", "off"):
        return False
    return bool(deepseek_api_key())

