"""Walk-forward grid search: pure-function, look-ahead and read-only guard tests."""
from __future__ import annotations

import copy
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hsi_dashboard import param_search, sim_rules  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

CHECKS = [0, 0]


def check(cond, label):
    CHECKS[1] += 1
    if not cond:
        raise AssertionError(label)
    CHECKS[0] += 1


def days(n=140):
    d = date(2025, 1, 1)
    return [(d + timedelta(days=i)).strftime("%Y%m%d") for i in range(n)]


base = sim_rules.normalize_rules(None)

# ---- split_days: strict train < val, disjoint folds ------------------------
for folds in (1, 2):
    sp = param_search.split_days(days(), folds=folds)
    check(len(sp) == folds, f"split into {folds} folds")
    seen = []
    for s in sp:
        check(s["train"][1] < s["val"][0], f"fold {s['fold']} train ends before val starts")
        check(s["train_days"] >= param_search.MIN_TRAIN_DAYS, "train gate")
        check(s["val_days"] >= param_search.MIN_VAL_DAYS, "val gate")
        seen += [s["train"], s["val"]]
    ordered = [x for pair in seen for x in pair]
    check(all(ordered[i] <= ordered[i + 1] for i in range(len(ordered) - 1)),
          "fold boundaries never go backwards")
check(param_search.split_days(days(30)) == [], "too few days -> no split")
check(param_search.split_days(days(59)) == [], "below 60-day minimum -> no split")
check(param_search.split_days(days(), folds=3) == [], "3 folds need 180 days")
sp3 = param_search.split_days(days(200), folds=3)
check(len(sp3) == 3, "3 folds with 200 days")
check(all(s["train"][1] < s["val"][0] for s in sp3), "3-fold train before val")

# ---- grid -----------------------------------------------------------------
g2 = param_search.grid()
check(len(g2) == 9, "default 2 dims x 3 values = 9 grid points")
check(all(set(x) == {"wall_break_points", "take_profit_pct"} for x in g2),
      "default dims are wall break and take profit")
check(len(param_search.grid(list(param_search.SEARCH_DIMS))) == 27, "3 dims = 27 points")
check(param_search.grid(["nope"]) == [], "unknown dim ignored")
check(param_search.grid([]) == [], "empty dims -> empty grid")

# ---- apply_params: deep copy, correct path --------------------------------
combo = {"wall_break_points": 250, "take_profit_pct": 60, "stop_loss_pct": 70}
r = param_search.apply_params(base, combo)
check(r["entry"]["wall_break_points"] == 250, "entry path applied")
check(r["exit"]["take_profit_pct"] == 60, "exit tp path applied")
check(r["exit"]["stop_loss_pct"] == 70, "exit sl path applied")
check(base["entry"]["wall_break_points"] == 150 and base["exit"]["take_profit_pct"] == 100,
      "source rules untouched")
check(r is not base and r["entry"] is not base["entry"], "deep copy")
check(param_search.apply_params(base, {"unknown": 1})["entry"] == base["entry"],
      "unknown key ignored")

# ---- score ----------------------------------------------------------------
good = {"sharpe": 1.5, "max_drawdown_pct": 10.0, "trades": 30}
check(param_search.score(good) == 1.5 - 0.02 * 10, "sharpe minus drawdown penalty")
check(param_search.score({**good, "max_drawdown_pct": 30}) < param_search.score(good),
      "larger drawdown is penalised")
check(param_search.score({**good, "trades": 2}) < param_search.score(good),
      "too few trades is penalised")
check(param_search.score(None) == -0.2, "None metrics safe (few-trades penalty)")
check(param_search.score({"sharpe": "x", "trades": None}) == -0.2, "bad values safe")

# ---- plateau / stability --------------------------------------------------
flat = [{"train_score": 1.0 - 0.01 * i,
         "params": {"wall_break_points": 100 + 50 * (i % 3)}} for i in range(9)]
pl = param_search.robust_plateau(flat)
check(pl["size"] >= 3 and pl["verdict"] == "plateau", "flat region -> plateau")
check(set(pl["values"]["wall_break_points"]) == {100, 150, 200}, "plateau values collected")
spike = [{"train_score": 3.0, "params": {"a": 1}}] + [
    {"train_score": -1.0, "params": {"a": i}} for i in range(2, 10)]
check(param_search.robust_plateau(spike)["verdict"] == "spike", "isolated winner -> spike")
check(param_search.robust_plateau([])["verdict"] == "no_data", "empty -> no_data")
stb = param_search.stability([
    {"train_score": 2.0, "val_score": 0.4, "val_metrics": {"trades": 8}},
    {"train_score": 1.0, "val_score": -0.2, "val_metrics": {"trades": 4}},
])
check(stb["val_mean"] == 0.1 and stb["val_worst"] == -0.2, "val mean / worst")
check(stb["train_val_gap"] == 1.9 and stb["overfit_flag"], "gap flags overfit")
check(stb["trades_range"] == [4, 8], "trades range")

# ---- run_search: validation never influences ranking ---------------------
calls = []


def runner(rules, a, b):
    calls.append((a, b, copy.deepcopy(rules)))
    w = rules["entry"]["wall_break_points"]
    tp = rules["exit"]["take_profit_pct"]
    return {"sharpe": 1.0 + (150 - abs(w - 150)) / 100.0 + tp / 1000.0,
            "max_drawdown_pct": 12.0, "trades": 30,
            "total_return_pct": 6.0, "win_rate_pct": 55.0}


sp = param_search.split_days(days(), folds=1)[0]
train_span, val_span = sp["train"], sp["val"]
res = param_search.run_search(base, days(), runner=runner, folds=1)
check(res["status"] == "ok" and len(res["ranked"]) == 9, "9 ranked grid points")
check(all(r["train_score"] >= r2["train_score"]
          for r, r2 in zip(res["ranked"], res["ranked"][1:])), "ranked by train score")
check(res["best"]["params"] == res["ranked"][0]["params"], "best is top train")
train_calls = [c for c in calls if (c[0], c[1]) == train_span]
val_calls = [c for c in calls if (c[0], c[1]) == val_span]
check(len(train_calls) == 9, "every grid point scored on train")
check(len(val_calls) == param_search.TOP_K, "only top-K scored on validation")
check(all((c[2]["entry"]["wall_break_points"], c[2]["exit"]["take_profit_pct"])
          in [(r["params"]["wall_break_points"], r["params"]["take_profit_pct"])
              for r in res["ranked"][:param_search.TOP_K]] for c in val_calls),
      "validation winners were chosen before validation ran")
check(res["runner_calls"] == 12, "runner calls = 9 train + 3 val")
check(not any(c[0] > val_span[0] for c in train_calls), "no future data in train")
check("never influenced" in res["note"], "note states validation is not used for ranking")
check(base["entry"]["wall_break_points"] == 150, "base rules still untouched after search")
check(len(res["combos"]) == 9 and len(res["splits"]) == 1, "report carries grid and splits")

# runner failure isolation
def flaky(rules, a, b):
    raise RuntimeError("boom")

bad = param_search.run_search(base, days(), runner=flaky, folds=1)
check(bad["status"] == "no_results", "all-failing runner -> no_results")

# ---- result_frame ---------------------------------------------------------
fr = param_search.result_frame(res)
check(len(fr) == 9, "frame row count")
check(fr[0]["rank"] == 1 and "train_score" in fr[0] and "val_score" in fr[0],
      "frame columns")
check(fr[0]["val_score"] is not None and fr[-1]["val_score"] is None,
      "only top-K have validation scores")
check(all(isinstance(x["in_plateau"], int) for x in fr), "plateau flag is 0/1")

# ---- read-only / wiring / i18n guards ------------------------------------
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "hsi_dashboard", "param_search.py"), encoding="utf-8").read()
for kw in ("INSERT ", "UPDATE ", "DELETE ", "CREATE TABLE", "record_run",
           "save_ruleset", "commit("):
    check(kw not in src, f"param_search is pure/read-only: no {kw.strip()}")
check("from . import" not in src and "from hsi_dashboard" not in src,
      "param_search imports no project module (pure arithmetic)")
ui = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "hsi_dashboard", "simulator_ui.py"), encoding="utf-8").read()
check("render_param_search(rules, days)" in ui, "search section mounted on backtest tab")
check("param_search.run_search(" in ui, "UI calls run_search")
check("conn=conn" in ui, "UI reuses one read-only connection")
check("ps_run_btn" in ui, "search button wired")
check('not stb.get("val_positive")' in ui, "UI warns when no validation score is positive")

ps_keys = [k for k in _MESSAGES["zh-Hant"] if k.startswith("ps_")]
check(len(ps_keys) >= 25, f"zh-Hant ps keys ({len(ps_keys)})")
for k in ps_keys:
    check(k in _MESSAGES["en"], f"en has {k}")
check(set(k for k in _MESSAGES["en"] if k.startswith("ps_")) == set(ps_keys),
      "zh/en ps keys match exactly")
for k in ("ps_dim_wall_break_points", "ps_dim_take_profit_pct", "ps_dim_stop_loss_pct"):
    check(k in _MESSAGES["zh-Hant"] and k in _MESSAGES["en"], f"dim label {k}")

print(f"PASS {CHECKS[0]}/{CHECKS[1]} param_search checks")
