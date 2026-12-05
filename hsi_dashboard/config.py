from __future__ import annotations

import os
from pathlib import Path

CONTRACT_MULTIPLIER = 50
UNDERLYING_DEFAULT = "HK.800000"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_PATH = PROJECT_ROOT / "data" / "oi_snapshots.json"

# Three monthly boards: near / next / quarter (strike distance tolerance for resonance).
RESONANCE_STRIKE_TOLERANCE = 250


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
    try:
        import streamlit as st

        return bool(st.secrets.get("USE_MOCK_DATA", False))
    except Exception:
        return False


def opend_connect_timeout() -> int:
    try:
        import streamlit as st

        return int(st.secrets.get("OPEND_CONNECT_TIMEOUT", 45))
    except Exception:
        return int(os.environ.get("OPEND_CONNECT_TIMEOUT", 45))


def live_opend_enabled() -> bool:
    """
    Live Futu OpenD fetch. Must be false on share.streamlit.app (cannot reach your ECS OpenD;
    Futu also restricts public-cloud OpenD). True for local run + SSH tunnel, or Streamlit on same ECS.
    """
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

