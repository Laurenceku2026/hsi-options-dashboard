"""Server-side live paper-trading engine (5-minute cadence).

A session, once enabled, keeps running on the ECS whether or not anybody has
the page open: ``scripts/run_paper_sessions.py`` is triggered by a systemd
timer, reads the newest 5-minute option-chain bar from ``flow_snapshot`` and
applies the owner's ruleset.  No real orders are ever placed.

The rule document is the same one used by ``sim_engine.run_backtest``, but the
execution clock is intraday (T+0 is allowed for HSI options): a signal
computed on bar N is filled on the *next available bar*, using that bar's real
bid/ask.  Prices are index points, cash is HK$, multiplier HK$50 per point.
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from . import flow_snapshot, hkex_daily, sim_engine, sim_rules

CONTRACT_MULTIPLIER = sim_engine.CONTRACT_MULTIPLIER
EXCHANGE_FEE_PER_SIDE = sim_engine.EXCHANGE_FEE_PER_SIDE
MIN_TICK_POINTS = sim_engine.MIN_TICK_POINTS

Key = sim_engine.Key

SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_paper_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner TEXT NOT NULL,
    ruleset_name TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    cash REAL NOT NULL,
    equity REAL NOT NULL,
    peak_equity REAL NOT NULL,
    last_ts TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    stopped_at TEXT,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_paper_active
    ON sim_paper_sessions(owner) WHERE status='running';
CREATE TABLE IF NOT EXISTS sim_paper_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    pid INTEGER NOT NULL,
    expiry TEXT, strike INTEGER, cp TEXT, qty INTEGER, lots INTEGER,
    entry_points REAL, fees_open REAL, structure TEXT, direction TEXT,
    opened_ts TEXT, opened_d TEXT, state TEXT NOT NULL DEFAULT 'open'
);
CREATE INDEX IF NOT EXISTS ix_paper_pos_session ON sim_paper_positions(session_id, state);
CREATE TABLE IF NOT EXISTS sim_paper_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT DEFAULT '',
    pnl REAL DEFAULT 0,
    equity REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_paper_events_session ON sim_paper_events(session_id, id DESC);
"""


class PaperError(ValueError):
    pass


def connect():
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return flow_snapshot.hkt_now().isoformat(timespec="seconds")


def _fresh_state() -> Dict[str, Any]:
    return {
        "vol_hist": {}, "last_volume": {}, "last_oi": {},
        "spot_hist": [], "last_entry_ts": "", "entries_day": "", "entries_today": 0,
        "day_start_equity": 0.0, "halted_day": "",
    }


def start(owner: str, name: str, rules: Dict[str, Any], conn=None) -> int:
    """Enable a session. One active session per account."""
    owner = owner.strip().lower()
    r = sim_rules.normalize_rules(rules)
    own = conn is None
    c = conn or connect()
    try:
        now = _now()
        c.execute(
            "UPDATE sim_paper_sessions SET status='stopped', stopped_at=? "
            "WHERE owner=? AND status='running'", (now, owner),
        )
        cur = c.execute(
            "INSERT INTO sim_paper_sessions "
            "(owner,ruleset_name,payload,status,cash,equity,peak_equity,last_ts,state,"
            " started_at,stopped_at,created_at) VALUES (?,?,?,'running',?,?,?,'',?,?,NULL,?)",
            (owner, name, json.dumps(r, ensure_ascii=False, sort_keys=True),
             float(r["capital"]), float(r["capital"]), float(r["capital"]),
             json.dumps({**_fresh_state(), "day_start_equity": float(r["capital"])}), now, now),
        )
        sid = int(cur.lastrowid)
        _event(c, sid, "", "start", f"{name}; capital {float(r['capital']):,.0f}", 0.0,
               float(r["capital"]))
        c.commit()
        return sid
    finally:
        if own:
            c.close()


def update_rules(owner: str, rules: Dict[str, Any], name: Optional[str] = None,
                 conn=None) -> bool:
    """Replace the rules of a running session; effective on the next 5-min bar.

    The session's cash, equity, open positions and history stay untouched, so
    a user can tune parameters on the simulator page without wiping the run.
    """
    r = sim_rules.normalize_rules(rules)
    own = conn is None
    c = conn or connect()
    try:
        sess = active_session(owner, conn=c)
        if not sess:
            return False
        new_name = (name or sess["ruleset_name"]).strip() or sess["ruleset_name"]
        c.execute(
            "UPDATE sim_paper_sessions SET payload=?, ruleset_name=? WHERE id=?",
            (json.dumps(r, ensure_ascii=False, sort_keys=True), new_name, int(sess["id"])),
        )
        _event(c, int(sess["id"]), sess["last_ts"] or "", "rules",
               f"rules updated ({new_name})", 0.0, float(sess["equity"]))
        c.commit()
        return True
    finally:
        if own:
            c.close()


def stop(owner: str, conn=None) -> None:
    own = conn is None
    c = conn or connect()
    try:
        c.execute(
            "UPDATE sim_paper_sessions SET status='stopped', stopped_at=? "
            "WHERE owner=? AND status='running'", (_now(), owner.strip().lower()),
        )
        c.commit()
    finally:
        if own:
            c.close()


def reset(owner: str, name: str, rules: Dict[str, Any], conn=None) -> int:
    """Wipe this owner's paper history and start again from fresh capital."""
    own = conn is None
    c = conn or connect()
    try:
        ids = [r["id"] for r in c.execute(
            "SELECT id FROM sim_paper_sessions WHERE owner=?", (owner.strip().lower(),)
        )]
        for sid in ids:
            c.execute("DELETE FROM sim_paper_positions WHERE session_id=?", (sid,))
            c.execute("DELETE FROM sim_paper_events WHERE session_id=?", (sid,))
        c.execute("DELETE FROM sim_paper_sessions WHERE owner=?", (owner.strip().lower(),))
        c.commit()
        return start(owner, name, rules, conn=c)
    finally:
        if own:
            c.close()


def active_session(owner: str, conn=None) -> Optional[Dict[str, Any]]:
    own = conn is None
    c = conn or connect()
    try:
        row = c.execute(
            "SELECT * FROM sim_paper_sessions WHERE owner=? AND status='running' "
            "ORDER BY id DESC LIMIT 1", (owner.strip().lower(),),
        ).fetchone()
        return dict(row) if row else None
    finally:
        if own:
            c.close()


def latest_session(owner: str, conn=None) -> Optional[Dict[str, Any]]:
    own = conn is None
    c = conn or connect()
    try:
        row = c.execute(
            "SELECT * FROM sim_paper_sessions WHERE owner=? ORDER BY id DESC LIMIT 1",
            (owner.strip().lower(),),
        ).fetchone()
        return dict(row) if row else None
    finally:
        if own:
            c.close()


def positions(session_id: int, conn=None, open_only: bool = True) -> List[Dict[str, Any]]:
    own = conn is None
    c = conn or connect()
    try:
        sql = "SELECT * FROM sim_paper_positions WHERE session_id=?"
        if open_only:
            sql += " AND state='open'"
        return [dict(r) for r in c.execute(sql + " ORDER BY id", (session_id,))]
    finally:
        if own:
            c.close()


def events(session_id: int, limit: int = 100, conn=None) -> List[Dict[str, Any]]:
    own = conn is None
    c = conn or connect()
    try:
        return [dict(r) for r in c.execute(
            "SELECT * FROM sim_paper_events WHERE session_id=? ORDER BY id DESC LIMIT ?",
            (session_id, int(limit)),
        )]
    finally:
        if own:
            c.close()


def _event(c, sid: int, ts: str, kind: str, detail: str,
          pnl: float = 0.0, equity: float = 0.0) -> None:
    c.execute(
        "INSERT INTO sim_paper_events (session_id,ts,kind,detail,pnl,equity) "
        "VALUES (?,?,?,?,?,?)", (sid, ts, kind, detail, round(pnl, 2), round(equity, 2)),
    )


def _key_str(key: Key) -> str:
    return f"{key[0]}|{key[1]}{key[2]}"


def _mid(chain: Dict[Key, Dict[str, Any]], key: Key,
         rules: Dict[str, Any]) -> Optional[float]:
    row = chain.get(key)
    if row is None:
        return None
    bid, ask, last = float(row["bid"] or 0), float(row["ask"] or 0), float(row["last"] or 0)
    if ask >= bid > 0:
        return (bid + ask) / 2
    if last > 0:
        return last
    return None


def _fill(chain: Dict[Key, Dict[str, Any]], key: Key, qty: int,
          rules: Dict[str, Any]) -> Optional[float]:
    m = _mid(chain, key, rules)
    if m is None:
        return None
    row = chain[key]
    bid, ask = float(row["bid"] or 0), float(row["ask"] or 0)
    half = rules["cost"]["spread_points"] / 2
    if ask < bid or bid <= 0:
        bid, ask = max(1.0, m - half), m + half
    slip = rules["cost"]["slippage_ticks"] * MIN_TICK_POINTS
    return max(1.0, (ask + slip) if qty > 0 else (bid - slip))


def _fees(lots: int, n_legs: int, rules: Dict[str, Any]) -> float:
    return (rules["cost"]["commission_per_side"] + EXCHANGE_FEE_PER_SIDE) * lots * n_legs


def _spot(chain: Dict[Key, Dict[str, Any]]) -> Optional[float]:
    for row in chain.values():
        s = float(row.get("spot") or 0)
        if s > 0:
            return s
    # Fallback: put-call parity on the nearest expiry (F ~= K + C - P).
    cand: List[Tuple[float, float]] = []
    for key, row in chain.items():
        if key[2] != "C":
            continue
        put = chain.get((key[0], key[1], "P"))
        c, p = _mid(chain, key, {}), _mid(chain, (key[0], key[1], "P"), {})
        if c is None or p is None or put is None or c <= 0 or p <= 0:
            continue
        cand.append((abs(c - p), key[1] + c - p))
    if len(cand) < 3:
        return None
    cand.sort()
    return sum(v for _, v in cand[:6]) / 6


def _bar_dt(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y%m%d%H%M")


def _dte(exp: str, ts: str, all_days: List[str]) -> int:
    ed = sim_engine.expiry_trading_day(exp, all_days)
    if not ed:
        return 10 ** 6
    try:
        return max(0, (_bar_dt(ed + "0000") - _bar_dt(ts)).days)
    except ValueError:
        return 10 ** 6


def _signals(chain: Dict[Key, Dict[str, Any]], rules: Dict[str, Any],
             exp: str, strikes: List[int], spot: float, cp: str,
             state: Dict[str, Any]) -> Tuple[Dict[str, bool], Optional[str]]:
    e, s = rules["entry"], rules["selection"]
    center = sim_engine.nearest_strike_index(strikes, spot, 0)
    window = s["strikes_around_atm"]
    lo, hi = max(0, (center or 0) - window), min(len(strikes), (center or 0) + window + 1)
    sel = strikes[lo:hi]
    oi_change = sum(
        int(chain.get((exp, k, cp), {}).get("oi_change") or 0) for k in sel
    )
    volume = sum(int(chain.get((exp, k, cp), {}).get("dv") or 0) for k in sel)
    hist: List[float] = []
    for k in sel:
        hist.extend(state["vol_hist"].get(_key_str((exp, k, cp)), []))
    avg = sum(hist) / len(hist) if hist else 0.0

    near = [k for k in strikes if abs(k - spot) <= max(window, 1) * 400] or strikes
    call_oi = [(int(chain[(exp, k, "C")]["oi"] or 0), k)
               for k in near if (exp, k, "C") in chain]
    put_oi = [(int(chain[(exp, k, "P")]["oi"] or 0), k)
              for k in near if (exp, k, "P") in chain]
    resistance = max(call_oi)[1] if call_oi else None
    support = max(put_oi)[1] if put_oi else None
    wall_dir = None
    if resistance is not None and spot > resistance + e["wall_break_points"]:
        wall_dir = "call"
    elif support is not None and spot < support - e["wall_break_points"]:
        wall_dir = "put"
    return {
        "always": True,
        "oi_change": abs(oi_change) >= e["oi_change_min"],
        "volume_surge": avg > 0 and volume >= e["volume_surge_multiple"] * avg,
        "wall_break": wall_dir is not None,
    }, wall_dir


def _apply_bar(chain: Dict[Key, Dict[str, Any]], rules: Dict[str, Any],
               state: Dict[str, Any], ts: str) -> None:
    """Attach per-bar deltas (dv, oi_change) and update rolling history."""
    last_vol, last_oi = state["last_volume"], state["last_oi"]
    for key, row in chain.items():
        ks = _key_str(key)
        vol = int(row.get("volume") or 0)
        oi = int(row.get("oi") or 0)
        dv = max(0, vol - int(last_vol.get(ks, vol)))
        doc = oi - int(last_oi.get(ks, oi))
        row["dv"], row["oi_change"] = dv, doc
        hist = state["vol_hist"].setdefault(ks, [])
        hist.append(dv)
        del hist[:-10]
        last_vol[ks], last_oi[ks] = vol, oi


def _day_range(c, today: str, rules: Dict[str, Any]):
    """Fixed or research OI range for today; None when the arm is off/unavailable."""
    g = rules["range"]
    if not g["enabled"]:
        return None
    lo, hi = float(g["fixed_low"]), float(g["fixed_high"])
    if g["source"] == "research_oi_range" and c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_oi_range'"
    ).fetchone():
        row = c.execute(
            "SELECT range_low, range_high FROM research_oi_range "
            "WHERE d=? ORDER BY captured_at DESC LIMIT 1", (today,)
        ).fetchone()
        if row and row[0] is not None and row[1] is not None:
            lo, hi = float(row[0]), float(row[1])
    return (lo, hi) if hi > lo else None


def _range_state(state: Dict[str, Any], today: str) -> Dict[str, Any]:
    rs = state.setdefault("range", {})
    if rs.get("day") != today:
        rs.clear()
        rs["day"] = today
    return rs


def _edge_direction(rules: Dict[str, Any], rs: Dict[str, Any], spot: float,
                    rng) -> Optional[str]:
    """摸頂底：觸底反彈買上、觸頂回落沽，需最少反轉點數確認。"""
    g = rules["range"]
    rev = float(g["min_reversal_points"])
    low, high = rs.get("low", spot), rs.get("high", spot)
    if low <= rng[0] and spot >= low + rev and rs.get("edge_fired") != "call":
        return "call"
    if high >= rng[1] and spot <= high - rev and rs.get("edge_fired") != "put":
        return "put"
    return None


def _is_month_end(today: str, dte: int) -> bool:
    """Approximation for 月底/期業日: late calendar days or the expiry week."""
    return int(today[6:8]) >= 28 or dte <= 5


def _tick_session(c, sess: Dict[str, Any], ts: str, all_days: List[str]) -> Dict[str, Any]:
    sid, rules = int(sess["id"]), sim_rules.normalize_rules(json.loads(sess["payload"]))
    state = {**_fresh_state(), **json.loads(sess["state"] or "{}")}
    chain = flow_snapshot.bar_chain(c, ts)
    if not chain:
        return {"session": sid, "rows": 0, "status": "empty"}
    _apply_bar(chain, rules, state, ts)
    spot = _spot(chain)
    cash = float(sess["cash"])
    today = ts[:8]
    rng = _day_range(c, today, rules)
    rs = _range_state(state, today)
    if spot is not None:
        rs["low"] = min(rs.get("low", spot), spot)
        rs["high"] = max(rs.get("high", spot), spot)
        rs["spot"] = spot

    def mid(key: Key) -> Optional[float]:
        return _mid(chain, key, rules)

    # -- 1. Exits ----------------------------------------------------------
    legs = positions(sid, conn=c)
    by_pid: Dict[int, List[Dict[str, Any]]] = {}
    for leg in legs:
        by_pid.setdefault(int(leg["pid"]), []).append(leg)
    opened = 0
    for pid, group in by_pid.items():
        vals = [mid((g["expiry"], int(g["strike"]), g["cp"])) for g in group]
        if any(v is None for v in vals):
            continue
        value = sum(int(g["qty"]) * float(v) for g, v in zip(group, vals))
        entry = float(group[0]["entry_points"])
        lots = int(group[0]["lots"])
        fees_open = float(group[0]["fees_open"])
        pnl_pct = (value - entry) / max(abs(entry), 1.0) * 100
        try:
            hold_days = (_bar_dt(ts) - _bar_dt(group[0]["opened_ts"])).days
        except (ValueError, TypeError):
            hold_days = 0
        dte = _dte(group[0]["expiry"], ts, all_days)
        rng_reason = ""
        if rng and rules["range"]["enabled"] and spot is not None:
            g = rules["range"]
            width = rng[1] - rng[0]
            target = float(g["target_points"]) or width * float(g["max_capture_pct"]) / 100
            entry_spots = rs.setdefault("entry_spot", {})
            extremes = rs.setdefault("extreme", {})
            key = str(pid)
            if key not in entry_spots:
                entry_spots[key] = spot
            bull = group[0]["direction"] == "call"
            extremes[key] = max(extremes.get(key, spot), spot) if bull else \
                min(extremes.get(key, spot), spot)
            move = (extremes[key] - entry_spots[key]) if bull else \
                (entry_spots[key] - extremes[key])
            if move >= target:
                rng_reason = "range_target"
            elif g["exit_on_edge"]:
                if bull and rs.get("high", 0) >= rng[1] \
                        and spot <= rs["high"] - g["min_reversal_points"]:
                    rng_reason = "range_reversal"
                elif (not bull) and rs.get("low", 0) <= rng[0] \
                        and spot >= rs["low"] + g["min_reversal_points"]:
                    rng_reason = "range_reversal"
        reason = ""
        if rng_reason:
            reason = rng_reason
        elif pnl_pct >= rules["exit"]["take_profit_pct"]:
            reason = "take_profit"
        elif pnl_pct <= -rules["exit"]["stop_loss_pct"]:
            reason = "stop_loss"
        elif hold_days >= rules["exit"]["max_hold_days"]:
            reason = "max_hold"
        elif dte <= rules["selection"]["exit_before_expiry_days"]:
            reason = "before_expiry"
        if not reason:
            continue
        f = _fees(lots, len(group), rules)
        cash += value * CONTRACT_MULTIPLIER * lots - f
        pnl = (value - entry) * CONTRACT_MULTIPLIER * lots - fees_open - f
        desc = " ".join(f"{'L' if int(g['qty']) > 0 else 'S'} {g['expiry']} {g['strike']}{g['cp']}" for g in group)
        equity_now = cash + sum(
            sum(int(g["qty"]) * (mid((g["expiry"], int(g["strike"]), g["cp"])) or 0)
                for g in pg) * CONTRACT_MULTIPLIER * int(pg[0]["lots"])
            for p, pg in by_pid.items() if p != pid
        )
        _event(c, sid, ts, "close", f"{reason} | {desc}", pnl, equity_now)
        c.execute("UPDATE sim_paper_positions SET state='closed' WHERE session_id=? AND pid=?",
                  (sid, pid))
        opened += 1

    open_groups: Dict[int, List[Dict[str, Any]]] = {}
    for leg in positions(sid, conn=c):
        open_groups.setdefault(int(leg["pid"]), []).append(leg)

    equity = cash + sum(
        sum(int(g["qty"]) * (mid((g["expiry"], int(g["strike"]), g["cp"])) or 0)
            for g in pg) * CONTRACT_MULTIPLIER * int(pg[0]["lots"])
        for pg in open_groups.values()
    )

    if state.get("entries_day") != today:
        state["entries_day"], state["entries_today"] = today, 0
        state["day_start_equity"], state["halted_day"] = equity, ""
    limit = rules["risk"]["daily_loss_limit"]
    if limit > 0 and float(state.get("day_start_equity") or equity) - equity > limit:
        state["halted_day"] = today
        _event(c, sid, ts, "risk_halt", "daily loss limit", 0.0, equity)

    # -- 2. Entries (next-bar fills; no same-bar look-ahead) ----------------
    entered = 0
    e, s, o = rules["entry"], rules["selection"], rules["order"]
    exps = sim_engine.ordered_expiries(chain, today)
    if (spot is not None and exps and state.get("halted_day") != today
            and len(open_groups) < rules["risk"]["max_positions"]):
        if spot is not None:
            state["spot_hist"].append(spot)
            del state["spot_hist"][-21:]
        want = e["signals"]
        g = rules["range"]
        edge_dir = (_edge_direction(rules, rs, spot, rng)
                    if rng and g["enabled"] and g["entry_on_edge"] else None)
        for choice in s["expiries"]:
            ei = {"near": 0, "next": 1, "quarter": 2}.get(choice, 99)
            if ei >= len(exps):
                continue
            exp = exps[ei]
            dte = _dte(exp, ts, all_days)
            if dte <= 0 or dte > s["max_days_to_expiry"]:
                continue
            if dte <= 5 and not rules["session"]["entry_on_expiry_week"]:
                continue
            strikes = sim_engine.strikes_for(chain, exp)
            guess = sim_engine._direction(rules, state["spot_hist"], None)
            cp = "C" if guess == "call" else "P"
            fired, wall_dir = _signals(chain, rules, exp, strikes, spot, cp, state)
            passed = all(fired[x] for x in want) if e["signal_mode"] == "all" else any(fired[x] for x in want)
            if edge_dir:
                passed = True  # 摸頂底是獨立入場模式，不再等常規訊號
            if not passed:
                continue
            direction = edge_dir or sim_engine._direction(rules, state["spot_hist"], wall_dir)
            specs = sim_engine._leg_specs(o["structure"], direction, exp, strikes, spot, rules)
            if specs is None:
                continue
            primary = (exp, specs[0][0], specs[0][1])
            row = chain.get(primary)
            if row is None:
                continue
            px0 = mid(primary)
            if px0 is None or px0 < s["min_premium"] or int(row["oi"] or 0) < s["min_oi"] or int(row["dv"] or 0) < s["min_volume"]:
                continue
            combo = o["structure"] in ("1c1p", "1c2p")
            if combo and rng and g["enabled"]:
                if g["month_end_combo"] and not _is_month_end(today, dte):
                    continue
                if g["max_combo_premium"] > 0 and px0 > g["max_combo_premium"]:
                    continue
            if any((exp, k, cc) not in chain for k, cc, _ in specs):
                continue
            leg_rows: List[Tuple[str, int, str, int, float]] = []
            net = 0.0
            ok = True
            for strike, cc, qty in specs:
                px = _fill(chain, (exp, strike, cc), qty, rules)
                if px is None:
                    ok = False
                    break
                leg_rows.append((exp, strike, cc, qty, px))
                net += qty * px
            if not ok:
                continue
            eff_lots = o["lots"]
            if rng and g["enabled"] and _is_month_end(today, dte):
                eff_lots = max(1, int(round(o["lots"] * g["defensive_lots_scale"])))
            f = _fees(eff_lots, len(leg_rows), rules)
            cost_hkd = net * CONTRACT_MULTIPLIER * eff_lots + f
            if cost_hkd > 0 and cost_hkd > rules["capital"] * rules["risk"]["max_premium_pct"] / 100:
                continue
            short_exposure = sum(
                -qty * px * CONTRACT_MULTIPLIER * eff_lots for _, _, _, qty, px in leg_rows if qty < 0
            )
            if short_exposure > rules["capital"] * rules["risk"]["max_margin_pct"] / 100:
                continue
            if e["cooldown_days"] and state.get("last_entry_ts"):
                try:
                    if (_bar_dt(ts) - _bar_dt(state["last_entry_ts"])).days < e["cooldown_days"]:
                        continue
                except ValueError:
                    pass
            if state["entries_today"] >= e["max_entries_per_day"]:
                break
            cash -= cost_hkd
            pid = int(c.execute(
                "SELECT COALESCE(MAX(pid),0)+1 n FROM sim_paper_positions WHERE session_id=?",
                (sid,),
            ).fetchone()["n"])
            for exp2, strike, cc, qty, px in leg_rows:
                c.execute(
                    "INSERT INTO sim_paper_positions "
                    "(session_id,pid,expiry,strike,cp,qty,lots,entry_points,fees_open,"
                    " structure,direction,opened_ts,opened_d,state) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'open')",
                    (sid, pid, exp2, strike, cc, qty, eff_lots, net, f,
                     o["structure"], direction, ts, today),
                )
            _event(c, sid, ts, "open",
                   f"{o['structure']} {direction} | " + " ".join(
                       f"{'L' if q > 0 else 'S'} {exp2} {k}{cc}" for exp2, k, cc, q, _ in leg_rows),
                   0.0, equity)
            state["last_entry_ts"] = ts
            state["entries_today"] = int(state["entries_today"]) + 1
            entered += 1
            if edge_dir:
                rs["edge_fired"] = edge_dir
            if len(open_groups) + entered >= rules["risk"]["max_positions"]:
                break

    # -- 3. Persist ---------------------------------------------------------
    equity = cash + sum(
        sum(int(g["qty"]) * (mid((g["expiry"], int(g["strike"]), g["cp"])) or 0)
            for g in pg) * CONTRACT_MULTIPLIER * int(pg[0]["lots"])
        for pg in _open_groups(c, sid)
    )
    c.execute(
        "UPDATE sim_paper_sessions SET cash=?, equity=?, peak_equity=?, last_ts=?, state=? "
        "WHERE id=?",
        (round(cash, 2), round(equity, 2), max(float(sess["peak_equity"]), equity),
         ts, json.dumps(state, ensure_ascii=False), sid),
    )
    return {"session": sid, "rows": len(chain), "status": "ok",
            "opened": entered, "closed": opened, "equity": round(equity, 2)}


def _open_groups(c, sid: int) -> List[List[Dict[str, Any]]]:
    groups: Dict[int, List[Dict[str, Any]]] = {}
    for leg in positions(sid, conn=c):
        groups.setdefault(int(leg["pid"]), []).append(leg)
    return list(groups.values())


def tick_all(conn=None, allowed: Optional[set] = None) -> List[Dict[str, Any]]:
    """Advance running sessions to the newest completed 5-minute bar.

    ``allowed`` is an optional set of owner emails (Pro accounts). When given,
    sessions belonging to anyone else are skipped, so a downgraded account
    cannot keep a simulator running in the background.
    """
    own = conn is None
    c = conn or connect()
    try:
        ts = flow_snapshot.latest_bar(c)
        if not ts:
            return []
        all_days = sim_engine.trading_days(c)
        out = []
        for sess in c.execute(
            "SELECT * FROM sim_paper_sessions WHERE status='running' AND last_ts < ?", (ts,)
        ).fetchall():
            if allowed is not None and str(sess["owner"]).strip().lower() not in allowed:
                continue
            try:
                res = _tick_session(c, dict(sess), ts, all_days)
                c.commit()
                out.append(res)
            except Exception as exc:  # noqa: BLE001 - one bad session must not stop others
                out.append({"session": int(sess["id"]), "status": "error",
                            "note": f"{type(exc).__name__}: {str(exc)[:180]}"})
        return out
    finally:
        if own:
            c.close()
