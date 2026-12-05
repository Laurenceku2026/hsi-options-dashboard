from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional

from .config import SNAPSHOT_PATH


def _load() -> Dict[str, Any]:
    if not SNAPSHOT_PATH.exists():
        return {"days": {}}
    try:
        return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"days": {}}


def _save(payload: Dict[str, Any]) -> None:
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def previous_trading_day_key(before: Optional[date] = None) -> Optional[str]:
    """Latest stored snapshot date strictly before ``before`` (default today)."""
    ref = before or date.today()
    days = _load().get("days", {})
    keys = sorted(k for k in days if k < ref.isoformat())
    return keys[-1] if keys else None


def oi_for_date(day_key: str) -> Dict[str, float]:
    days = _load().get("days", {})
    row = days.get(day_key, {})
    return {k: float(v) for k, v in row.items()}


def save_today_snapshot(oi_by_code: Dict[str, float], *, on_day: Optional[date] = None) -> str:
    key = (on_day or date.today()).isoformat()
    payload = _load()
    payload.setdefault("days", {})[key] = {k: float(v) for k, v in oi_by_code.items()}
    _save(payload)
    return key


def snapshot_path_display() -> Path:
    return SNAPSHOT_PATH