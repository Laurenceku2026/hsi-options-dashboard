"""User-defined rulesets for the simulator / backtest.

One ruleset is a plain JSON document shared by the live simulator and the
event-replay backtester, so both always apply identical rules.  The document is
validated and normalised before it is ever persisted or executed.

Exchange-hard rules (contract multiplier HK$50, minimum tick 1 point, European
exercise, HK$10.54 exchange + SFC levy per side) are deliberately NOT part of
the editable rules; see ``sim_engine``.
"""
from __future__ import annotations

import copy
import json
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from . import hkex_daily

SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_rulesets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL,
    name TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (owner, name)
);
CREATE TABLE IF NOT EXISTS sim_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL,
    ruleset_name TEXT NOT NULL,
    start_d TEXT NOT NULL,
    end_d TEXT NOT NULL,
    created_at TEXT NOT NULL,
    summary TEXT NOT NULL
);
"""

STRUCTURES = (
    "long_call", "long_put", "short_call", "short_put",
    "bull_call_spread", "bear_put_spread",
    "1c1p", "1c2p",
)
SIGNALS = ("oi_change", "volume_surge", "wall_break", "always")
EXPIRY_CHOICES = ("near", "next", "quarter")
DIRECTIONS = ("auto", "call", "put")
FILL_MODES = ("oqp", "mid", "auto")

DEFAULT_RULES: Dict[str, Any] = {
    "capital": 50_000,
    "selection": {
        "expiries": ["near"],
        "strikes_around_atm": 5,
        "min_oi": 100,
        "min_volume": 0,
        "min_premium": 5,
        "max_days_to_expiry": 90,
        "exit_before_expiry_days": 3,
    },
    "entry": {
        "signals": ["oi_change", "wall_break"],
        "signal_mode": "any",
        "oi_change_min": 200,
        "volume_surge_multiple": 2.0,
        "wall_break_points": 150,
        "direction": "auto",
        "momentum_lookback": 1,
        "cooldown_days": 0,
        "max_entries_per_day": 1,
    },
    "order": {
        "structure": "long_call",
        "lots": 1,
        "spread_width_strikes": 2,
        "strike_offset": 0,
    },
    "exit": {
        "take_profit_pct": 100.0,
        "stop_loss_pct": 50.0,
        "max_hold_days": 10,
    },
    "cost": {
        "commission_per_side": 20.0,
        "exchange_fee_per_side": 10.54,
        "slippage_ticks": 1,
        "spread_points": 2.0,
        "fill": "oqp",
    },
    "risk": {
        "max_positions": 5,
        "max_premium_pct": 20.0,
        "max_margin_pct": 30.0,
        "daily_loss_limit": 5_000.0,
    },
    "session": {
        "entry_on_expiry_week": False,
    },
    # 摸頂底區間交易：預設關閉，只有規則明確開啟才改變行為。
    # max_capture_pct 對應「唔好食到盡」（預計區間 200 點只吃 100-150 點）。
    # month_end_combo / max_combo_premium 對應月底期業日 + 低期權金的 1C1P/1C2P。
    "range": {
        "enabled": False,
        "source": "research_oi_range",
        "fixed_low": 0.0,
        "fixed_high": 0.0,
        "max_capture_pct": 60.0,
        "min_reversal_points": 50.0,
        "target_points": 0.0,
        "entry_on_edge": True,
        "exit_on_edge": True,
        "month_end_combo": False,
        "max_combo_premium": 0.0,
        "defensive_lots_scale": 0.5,
    },
}


class RulesetError(ValueError):
    pass


def _num(value: Any, label: str, lo: float, hi: float, *, integer: bool = False) -> float | int:
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise RulesetError(f"{label} must be a number") from exc
    if not lo <= v <= hi:
        raise RulesetError(f"{label} must be between {lo} and {hi}")
    return int(round(v)) if integer else round(v, 4)


def _choice(value: Any, label: str, choices: tuple) -> str:
    v = str(value)
    if v not in choices:
        raise RulesetError(f"{label} must be one of {', '.join(choices)}")
    return v


def _list_of(value: Any, label: str, choices: tuple) -> List[str]:
    if not isinstance(value, (list, tuple)) or not value:
        raise RulesetError(f"{label} must be a non-empty list")
    out = []
    for item in value:
        out.append(_choice(item, label, choices))
    return list(dict.fromkeys(out))


def normalize_rules(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Fill defaults, coerce types and reject out-of-range values."""
    if raw is None:
        return copy.deepcopy(DEFAULT_RULES)
    if not isinstance(raw, dict):
        raise RulesetError("ruleset must be a JSON object")
    src = {**DEFAULT_RULES, **raw}
    groups = ("selection", "entry", "order", "exit", "cost", "risk", "session", "range")
    for g in groups:
        v = src.get(g)
        if not isinstance(v, dict):
            raise RulesetError(f"{g} must be an object")
        src[g] = {**DEFAULT_RULES[g], **v}

    r: Dict[str, Any] = {"capital": _num(src["capital"], "capital", 10_000, 1_000_000_000)}
    s, e, o, x, c, k, ses, rg = (src[g] for g in groups)

    r["selection"] = {
        "expiries": _list_of(s["expiries"], "selection.expiries", EXPIRY_CHOICES),
        "strikes_around_atm": _num(s["strikes_around_atm"], "strikes_around_atm", 0, 20, integer=True),
        "min_oi": _num(s["min_oi"], "min_oi", 0, 1_000_000, integer=True),
        "min_volume": _num(s["min_volume"], "min_volume", 0, 1_000_000, integer=True),
        "min_premium": _num(s["min_premium"], "min_premium", 0, 10_000),
        "max_days_to_expiry": _num(s["max_days_to_expiry"], "max_days_to_expiry", 5, 400, integer=True),
        "exit_before_expiry_days": _num(s["exit_before_expiry_days"], "exit_before_expiry_days", 0, 30, integer=True),
    }
    r["entry"] = {
        "signals": _list_of(e["signals"], "entry.signals", SIGNALS),
        "signal_mode": _choice(e["signal_mode"], "signal_mode", ("any", "all")),
        "oi_change_min": _num(e["oi_change_min"], "oi_change_min", 0, 100_000),
        "volume_surge_multiple": _num(e["volume_surge_multiple"], "volume_surge_multiple", 1.0, 20.0),
        "wall_break_points": _num(e["wall_break_points"], "wall_break_points", 0, 3_000),
        "direction": _choice(e["direction"], "direction", DIRECTIONS),
        "momentum_lookback": _num(e["momentum_lookback"], "momentum_lookback", 1, 20, integer=True),
        "cooldown_days": _num(e["cooldown_days"], "cooldown_days", 0, 60, integer=True),
        "max_entries_per_day": _num(e["max_entries_per_day"], "max_entries_per_day", 1, 10, integer=True),
    }
    r["order"] = {
        "structure": _choice(o["structure"], "structure", STRUCTURES),
        "lots": _num(o["lots"], "lots", 1, 100, integer=True),
        "spread_width_strikes": _num(o["spread_width_strikes"], "spread_width_strikes", 1, 10, integer=True),
        "strike_offset": _num(o["strike_offset"], "strike_offset", -10, 10, integer=True),
    }
    r["exit"] = {
        "take_profit_pct": _num(x["take_profit_pct"], "take_profit_pct", 1, 1_000),
        "stop_loss_pct": _num(x["stop_loss_pct"], "stop_loss_pct", 1, 100),
        "max_hold_days": _num(x["max_hold_days"], "max_hold_days", 1, 250, integer=True),
    }
    r["cost"] = {
        "commission_per_side": _num(c["commission_per_side"], "commission_per_side", 0, 1_000),
        "exchange_fee_per_side": _num(c["exchange_fee_per_side"], "exchange_fee_per_side", 10.54, 10.54),
        "slippage_ticks": _num(c["slippage_ticks"], "slippage_ticks", 0, 20, integer=True),
        "spread_points": _num(c["spread_points"], "spread_points", 0, 200),
        "fill": _choice(c["fill"], "fill", FILL_MODES),
    }
    r["risk"] = {
        "max_positions": _num(k["max_positions"], "max_positions", 1, 50, integer=True),
        "max_premium_pct": _num(k["max_premium_pct"], "max_premium_pct", 1, 100),
        "max_margin_pct": _num(k["max_margin_pct"], "max_margin_pct", 1, 100),
        "daily_loss_limit": _num(k["daily_loss_limit"], "daily_loss_limit", 0, 1_000_000_000),
    }
    r["session"] = {
        "entry_on_expiry_week": bool(ses["entry_on_expiry_week"]),
    }
    r["range"] = {
        "enabled": bool(rg["enabled"]),
        "source": _choice(rg["source"], "range.source", ("research_oi_range", "fixed")),
        "fixed_low": _num(rg["fixed_low"], "range.fixed_low", 0, 100_000),
        "fixed_high": _num(rg["fixed_high"], "range.fixed_high", 0, 100_000),
        "max_capture_pct": _num(rg["max_capture_pct"], "range.max_capture_pct", 1, 100),
        "min_reversal_points": _num(rg["min_reversal_points"], "range.min_reversal_points", 0, 5_000),
        "target_points": _num(rg["target_points"], "range.target_points", 0, 10_000),
        "entry_on_edge": bool(rg["entry_on_edge"]),
        "exit_on_edge": bool(rg["exit_on_edge"]),
        "month_end_combo": bool(rg["month_end_combo"]),
        "max_combo_premium": _num(rg["max_combo_premium"], "range.max_combo_premium", 0, 10_000),
        "defensive_lots_scale": _num(rg["defensive_lots_scale"], "range.defensive_lots_scale", 0.1, 1),
    }
    # Unknown keys are dropped, so an old ruleset never injects hidden behaviour.
    return r


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def connect():
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def save_ruleset(owner: str, name: str, rules: Dict[str, Any], conn=None) -> int:
    name = name.strip()
    owner = owner.strip().lower()
    if not owner or not name:
        raise RulesetError("owner and name are required")
    if len(name) > 60:
        raise RulesetError("name is too long (max 60)")
    payload = json.dumps(normalize_rules(rules), ensure_ascii=False, sort_keys=True)
    own = conn is None
    c = conn or connect()
    try:
        now = _now()
        c.execute(
            "INSERT INTO sim_rulesets (owner, name, payload, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(owner, name) DO UPDATE SET "
            "payload=excluded.payload, updated_at=excluded.updated_at",
            (owner, name, payload, now, now),
        )
        c.commit()
        row = c.execute("SELECT id FROM sim_rulesets WHERE owner=? AND name=?", (owner, name)).fetchone()
        return int(row["id"])
    finally:
        if own:
            c.close()


def list_rulesets(owner: str, conn=None) -> List[Dict[str, Any]]:
    own = conn is None
    c = conn or connect()
    try:
        rows = c.execute(
            "SELECT id, owner, name, payload, created_at, updated_at FROM sim_rulesets "
            "WHERE owner=? ORDER BY updated_at DESC, id DESC",
            (owner.strip().lower(),),
        ).fetchall()
        return [
            {
                "id": r["id"], "owner": r["owner"], "name": r["name"],
                "rules": normalize_rules(json.loads(r["payload"])),
                "created_at": r["created_at"], "updated_at": r["updated_at"],
            }
            for r in rows
        ]
    finally:
        if own:
            c.close()


def get_ruleset(owner: str, name: str, conn=None) -> Optional[Dict[str, Any]]:
    for item in list_rulesets(owner, conn):
        if item["name"] == name:
            return item
    return None


def delete_ruleset(owner: str, name: str, conn=None) -> None:
    own = conn is None
    c = conn or connect()
    try:
        c.execute("DELETE FROM sim_rulesets WHERE owner=? AND name=?", (owner.strip().lower(), name))
        c.commit()
    finally:
        if own:
            c.close()


def copy_ruleset(owner: str, source: str, new_name: str, conn=None) -> int:
    item = get_ruleset(owner, source, conn)
    if item is None:
        raise RulesetError(f"ruleset {source} not found")
    return save_ruleset(owner, new_name, item["rules"], conn)


def presets() -> Dict[str, Dict[str, Any]]:
    """Ready-to-run starting points (all pass ``normalize_rules``)."""
    conservative = normalize_rules(None)
    conservative["entry"]["signals"] = ["wall_break"]
    conservative["entry"]["direction"] = "auto"
    conservative["exit"]["take_profit_pct"] = 60
    conservative["exit"]["stop_loss_pct"] = 40
    conservative["risk"]["max_positions"] = 3

    spread = normalize_rules(None)
    spread["order"]["structure"] = "bull_call_spread"
    spread["order"]["spread_width_strikes"] = 2
    spread["entry"]["signals"] = ["volume_surge"]
    spread["exit"]["max_hold_days"] = 15

    active = normalize_rules(None)
    active["entry"]["signals"] = ["oi_change", "volume_surge", "wall_break"]
    active["entry"]["signal_mode"] = "any"
    active["risk"]["max_positions"] = 8

    edge = normalize_rules(None)
    edge["range"]["enabled"] = True
    edge["range"]["source"] = "research_oi_range"
    edge["range"]["max_capture_pct"] = 60
    edge["range"]["min_reversal_points"] = 50
    edge["entry"]["signals"] = ["always"]
    edge["order"]["structure"] = "1c1p"
    return {
        "保守單腿": conservative,
        "牛市價差": spread,
        "積極訊號": active,
        "摸頂底區間": edge,
    }


def record_run(owner: str, name: str, start_d: str, end_d: str, summary: Dict[str, Any], conn=None) -> None:
    own = conn is None
    c = conn or connect()
    try:
        c.execute(
            "INSERT INTO sim_runs (owner, ruleset_name, start_d, end_d, created_at, summary) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (owner.strip().lower(), name, start_d, end_d, _now(),
             json.dumps(summary, ensure_ascii=False, default=str)),
        )
        c.commit()
    finally:
        if own:
            c.close()
