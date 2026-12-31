"""Walk-forward parameter search for simulator rulesets (research only).

Why this module exists
----------------------
The ruleset editor has ~34 fields and the HKEX daily chain has ~300 trading
days.  A naive "try every parameter, keep the best return" is exactly post-hoc
selection: it overfits one market regime and leaks the evaluation window into
the choice.  This module deliberately makes optimisation *hard to abuse*:

* Time is split into contiguous (train, validation) folds.  Parameters are
  ranked using TRAIN results only; the validation windows are never used to
  pick a winner, only to score the already-chosen top-K candidates.
* Only a small, pre-declared coarse grid is exposed (2 dims by default).
* The objective is risk-adjusted (Sharpe) with drawdown and too-few-trades
  penalties, so a single lucky trade cannot win.
* The output is a *robust plateau* (a region of similarly-scoring neighbours),
  never a single "optimal" point, plus an explicit train->validation gap.

The module is pure arithmetic over an injected ``runner``.  It never opens a
database, never writes a row, never mutates the caller's rules, and never
places an order.  The UI supplies
``lambda rules, a, b: sim_engine.run_backtest(rules, a, b).metrics``.
"""
from __future__ import annotations

import copy
import itertools
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

SEARCH_DIMS: Dict[str, Dict[str, Any]] = {
    "wall_break_points": {
        "path": ("entry", "wall_break_points"),
        "values": (100, 150, 250),
    },
    "take_profit_pct": {
        "path": ("exit", "take_profit_pct"),
        "values": (60, 100, 150),
    },
    "stop_loss_pct": {
        "path": ("exit", "stop_loss_pct"),
        "values": (30, 50, 70),
    },
}
DEFAULT_DIMS: Sequence[str] = ("wall_break_points", "take_profit_pct")
MIN_TRAIN_DAYS = 40
MIN_VAL_DAYS = 20
TOP_K = 3
PLATEAU_TOL = 0.20
PLATEAU_ABS = 0.05
MIN_TRADES = 20
DD_PENALTY = 0.02
TRADE_PENALTY = 0.01


def _f(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if out == out else default


def _mean(values: Iterable[float]) -> Optional[float]:
    xs = [float(v) for v in values]
    return sum(xs) / len(xs) if xs else None


def split_days(days: Iterable[str], folds: int = 1,
               train_ratio: float = 0.7) -> List[Dict[str, Any]]:
    """Contiguous rolling (train, validation) splits, strictly train < val.

    Each fold covers a disjoint slice of the timeline; inside a fold every
    training day precedes every validation day.  No future information can
    reach the parameter ranking.
    """
    ordered = sorted(str(d) for d in days)
    folds = max(1, int(folds))
    ratio = min(max(float(train_ratio), 0.5), 0.85)
    if len(ordered) < (MIN_TRAIN_DAYS + MIN_VAL_DAYS) * folds:
        return []
    size = len(ordered) // folds
    out: List[Dict[str, Any]] = []
    for i in range(folds):
        a = i * size
        b = (i + 1) * size if i < folds - 1 else len(ordered)
        seg = ordered[a:b]
        cut = int(len(seg) * ratio)
        train, val = seg[:cut], seg[cut:]
        if len(train) < MIN_TRAIN_DAYS or len(val) < MIN_VAL_DAYS:
            continue
        out.append({
            "fold": i + 1,
            "train": (train[0], train[-1]),
            "val": (val[0], val[-1]),
            "train_days": len(train),
            "val_days": len(val),
        })
    return out


def grid(dims: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """Cartesian product of the pre-declared coarse grid, in stable order."""
    wanted = list(dims) if dims is not None else list(DEFAULT_DIMS)
    keys = [k for k in SEARCH_DIMS if k in wanted]
    if not keys:
        return []
    pools = [tuple(SEARCH_DIMS[k]["values"]) for k in keys]
    return [dict(zip(keys, combo)) for combo in itertools.product(*pools)]


def apply_params(rules: Dict[str, Any], combo: Dict[str, Any]) -> Dict[str, Any]:
    """Return a deep copy with grid values applied; never mutate ``rules``."""
    out = copy.deepcopy(rules)
    for key, value in combo.items():
        spec = SEARCH_DIMS.get(key)
        if not spec:
            continue
        path = spec["path"]
        node: Dict[str, Any] = out
        for part in path[:-1]:
            node = node[part]
        node[path[-1]] = value
    return out


def score(metrics: Optional[Dict[str, Any]]) -> float:
    """Risk-adjusted objective with explicit penalties (higher is better).

    Sharpe is the main term.  Drawdown is charged directly, and a run with
    fewer than ``MIN_TRADES`` trades is penalised so a single lucky fill
    cannot dominate the ranking.
    """
    m = metrics or {}
    sharpe = _f(m.get("sharpe"))
    dd = max(0.0, _f(m.get("max_drawdown_pct")))
    trades = max(0.0, _f(m.get("trades")))
    return round(sharpe - DD_PENALTY * dd
                 - TRADE_PENALTY * max(0.0, MIN_TRADES - trades), 4)


def brief(metrics: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    m = metrics or {}
    return {
        "total_return_pct": round(_f(m.get("total_return_pct")), 2),
        "max_drawdown_pct": round(_f(m.get("max_drawdown_pct")), 2),
        "sharpe": round(_f(m.get("sharpe")), 3),
        "trades": int(_f(m.get("trades"))),
        "win_rate_pct": round(_f(m.get("win_rate_pct")), 2),
    }


def robust_plateau(ranked: Sequence[Dict[str, Any]], tol: float = PLATEAU_TOL) -> Dict[str, Any]:
    """Region of near-best TRAIN scores; a single winner is a spike, not a plateau."""
    if not ranked:
        return {"size": 0, "total": 0, "share": 0.0, "threshold": None,
                "values": {}, "verdict": "no_data"}
    best = float(ranked[0]["train_score"])
    threshold = best - abs(best) * float(tol) - PLATEAU_ABS
    keep = [r for r in ranked if float(r["train_score"]) >= threshold]
    values: Dict[str, List[Any]] = {}
    for r in keep:
        for k, v in r["params"].items():
            values.setdefault(k, [])
            if v not in values[k]:
                values[k].append(v)
    for k in values:
        values[k] = sorted(values[k])
    share = len(keep) / len(ranked)
    verdict = "plateau" if len(keep) >= 3 and share >= 0.30 else "spike"
    return {"size": len(keep), "total": len(ranked), "share": round(share, 3),
            "threshold": round(threshold, 4), "values": values, "verdict": verdict}


def stability(ranked: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Honest out-of-sample report: how much of the train edge survived."""
    val = [float(r["val_score"]) for r in ranked if r.get("val_score") is not None]
    trades = [float(r["val_metrics"]["trades"]) for r in ranked
              if r.get("val_metrics") and r["val_metrics"].get("trades") is not None]
    best_train = float(ranked[0]["train_score"]) if ranked else 0.0
    avg = _mean(val)
    gap = (best_train - avg) if avg is not None else None
    return {
        "val_mean": round(avg, 4) if avg is not None else None,
        "val_worst": round(min(val), 4) if val else None,
        "val_positive": sum(1 for v in val if v > 0),
        "val_count": len(val),
        "train_val_gap": round(gap, 4) if gap is not None else None,
        "overfit_flag": bool(gap is not None and gap > 0.5),
        "trades_range": [int(min(trades)), int(max(trades))] if trades else [],
    }


def run_search(base_rules: Dict[str, Any], days: Iterable[str], *,
               runner: Callable[[Dict[str, Any], str, str], Dict[str, Any]],
               folds: int = 1, dims: Optional[Iterable[str]] = None,
               top_k: int = TOP_K, train_ratio: float = 0.7) -> Dict[str, Any]:
    """Rank grid points on train folds, then score only top-K on validation.

    ``runner(rules, start, end)`` must return a metrics dict.  It is injected
    so this function stays pure and unit-testable without SQLite or Streamlit.
    """
    dims = list(dims) if dims is not None else list(DEFAULT_DIMS)
    splits = split_days(days, folds=folds, train_ratio=train_ratio)
    combos = grid(dims)
    out: Dict[str, Any] = {
        "status": "ok", "splits": splits, "dims": [d for d in SEARCH_DIMS if d in dims],
        "combos": combos, "ranked": [], "best": None, "plateau": {},
        "stability": {}, "top_k": max(1, int(top_k)), "runner_calls": 0,
        "note": "",
    }
    if not splits:
        out.update(status="insufficient_data",
                   note="Not enough trading days for a train/validation split")
        return out
    if not combos:
        out.update(status="no_grid", note="No search dimensions enabled")
        return out

    calls = 0
    ranked: List[Dict[str, Any]] = []
    for combo in combos:
        rules = apply_params(base_rules, combo)
        fold_train: List[Dict[str, Any]] = []
        errors: List[str] = []
        for sp in splits:
            try:
                m = runner(rules, sp["train"][0], sp["train"][1])
                calls += 1
                fold_train.append({"fold": sp["fold"], "score": score(m),
                                   "metrics": brief(m)})
            except Exception as exc:  # noqa: BLE001 - one bad window must not abort
                calls += 1
                errors.append(f"fold {sp['fold']}: {type(exc).__name__}")
        if not fold_train:
            continue
        ranked.append({
            "params": combo,
            "train_score": round(sum(x["score"] for x in fold_train) / len(fold_train), 4),
            "fold_train": fold_train,
            "train_metrics": brief({
                "sharpe": _mean([x["metrics"]["sharpe"] for x in fold_train]),
                "max_drawdown_pct": max(x["metrics"]["max_drawdown_pct"] for x in fold_train),
                "total_return_pct": _mean([x["metrics"]["total_return_pct"] for x in fold_train]),
                "trades": sum(x["metrics"]["trades"] for x in fold_train),
                "win_rate_pct": _mean([x["metrics"]["win_rate_pct"] for x in fold_train]),
            }),
            "val_score": None, "val_metrics": None, "fold_val": [], "errors": errors,
        })
    out["runner_calls"] = calls
    if not ranked:
        out.update(status="no_results", note="Every training run failed")
        return out
    ranked.sort(key=lambda r: r["train_score"], reverse=True)

    for row in ranked[:out["top_k"]]:
        rules = apply_params(base_rules, row["params"])
        fold_val: List[Dict[str, Any]] = []
        for sp in splits:
            try:
                m = runner(rules, sp["val"][0], sp["val"][1])
                calls += 1
                fold_val.append({"fold": sp["fold"], "score": score(m),
                                 "metrics": brief(m)})
            except Exception as exc:  # noqa: BLE001
                calls += 1
                row["errors"].append(f"val fold {sp['fold']}: {type(exc).__name__}")
        if fold_val:
            row["val_score"] = round(sum(x["score"] for x in fold_val) / len(fold_val), 4)
            row["val_metrics"] = brief({
                "sharpe": _mean([x["metrics"]["sharpe"] for x in fold_val]),
                "max_drawdown_pct": max(x["metrics"]["max_drawdown_pct"] for x in fold_val),
                "total_return_pct": _mean([x["metrics"]["total_return_pct"] for x in fold_val]),
                "trades": sum(x["metrics"]["trades"] for x in fold_val),
                "win_rate_pct": _mean([x["metrics"]["win_rate_pct"] for x in fold_val]),
            })
            row["fold_val"] = fold_val
    out["runner_calls"] = calls
    out["ranked"] = ranked
    out["best"] = ranked[0]
    out["plateau"] = robust_plateau(ranked)
    out["stability"] = stability(ranked)
    out["note"] = (
        "Parameters were ranked on TRAIN windows only; validation windows scored "
        "the pre-chosen top-K and never influenced the ranking. Plateau is a region, "
        "not a recommended setting. Research use only."
    )
    return out


def result_frame(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flat rows for a dataframe / CSV, one per grid point."""
    dims = result.get("dims") or []
    out: List[Dict[str, Any]] = []
    for i, row in enumerate(result.get("ranked") or [], 1):
        r: Dict[str, Any] = {"rank": i}
        for d in dims:
            r[d] = row["params"].get(d)
        r["train_score"] = row.get("train_score")
        r["val_score"] = row.get("val_score")
        tm = row.get("train_metrics") or {}
        vm = row.get("val_metrics") or {}
        r["train_return_pct"] = tm.get("total_return_pct")
        r["train_dd_pct"] = tm.get("max_drawdown_pct")
        r["train_trades"] = tm.get("trades")
        r["val_return_pct"] = vm.get("total_return_pct")
        r["val_dd_pct"] = vm.get("max_drawdown_pct")
        r["val_trades"] = vm.get("trades")
        r["in_plateau"] = int(result.get("plateau", {}).get("size", 0) > 0
                              and (row.get("train_score") or -1e9)
                              >= (result["plateau"].get("threshold") or 1e9))
        out.append(r)
    return out
