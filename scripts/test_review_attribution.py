"""Read-only review: error attribution, two calibrated bands, walk-forward replay."""
from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["HSI_MARKET_DB_PATH"] = os.path.join(
    tempfile.mkdtemp(prefix="hsi-review-"), "market.sqlite3")

from hsi_dashboard import hkex_daily, review_attribution as ra  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES, t  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


conn = hkex_daily.connect()
conn.executescript("""
CREATE TABLE IF NOT EXISTS daily_forecast_shadow (
    d TEXT NOT NULL, arm TEXT NOT NULL, model TEXT NOT NULL,
    anchor REAL, pred_high REAL, pred_low REAL, pred_close REAL,
    pred_dir TEXT, bias REAL, range_pct REAL, features TEXT NOT NULL DEFAULT '{}',
    actual_high REAL, actual_low REAL, actual_close REAL,
    dir_hit INTEGER, range_hit INTEGER, range_cover REAL, close_err REAL,
    captured_at TEXT NOT NULL, settled_at TEXT, PRIMARY KEY (d, arm)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ziwei_attributes (
    d TEXT NOT NULL, shichen TEXT NOT NULL DEFAULT '', palace TEXT NOT NULL DEFAULT '',
    star TEXT NOT NULL DEFAULT '', sihua TEXT NOT NULL DEFAULT '', target_point REAL,
    direction TEXT NOT NULL DEFAULT '', attribute TEXT NOT NULL, note TEXT DEFAULT '',
    owner TEXT DEFAULT '', created_at TEXT NOT NULL,
    PRIMARY KEY (d, shichen, attribute, owner)) WITHOUT ROWID;
""")

# 25 settled days: upper band systematically ~100 pts too low, lower ~50 too high.
# Days 1-12 -> attribute set A (small upper error), days 13-25 -> set B (+300).
DAYS = [f"202612{i:02d}" for i in range(1, 26)]
P_LO, P_HI = 22000.0, 22400.0
for i, d in enumerate(DAYS, start=1):
    group = "A" if i <= 12 else "B"
    hi_err = 100.0 + (i % 5) * 10.0 + (200.0 if group == "B" else 0.0)
    lo_err = -50.0 - (i % 3) * 10.0
    conn.execute(
        """INSERT INTO daily_forecast_shadow
           (d, arm, model, anchor, pred_high, pred_low, pred_close, pred_dir,
            actual_high, actual_low, actual_close, range_hit, dir_hit,
            range_cover, captured_at, settled_at)
           VALUES (?, 'v2', 'v2-night-anchor', ?, ?, ?, ?, 'up',
                   ?, ?, ?, 1, 1, 1.0, ?, ?)""",
        (d, 22200.0, P_HI, P_LO, 22200.0, P_HI + hi_err, P_LO + lo_err,
         (P_HI + hi_err + P_LO + lo_err) / 2, d + "T09:16:00", d + "T16:30:00"))
    conn.execute(
        """INSERT INTO ziwei_attributes
           (d, shichen, direction, attribute, created_at)
           VALUES (?, '午', 'up', ?, ?)""",
        (d, group, d + "T08:00:00"))
conn.commit()

# ---------------------------------------------------------------- quantiles
check(ra.quantile([], 0.5) == 0.0, "quantile empty -> 0")
check(ra.quantile([7.0], 0.9) == 7.0, "quantile single value")
check(ra.quantile([0.0, 10.0], 0.5) == 5.0, "quantile linear interpolation")
check(ra.quantile([0.0, 10.0, 20.0], 0.1) == 2.0, "quantile low tail")

# ------------------------------------------------------------- error rows
rows = ra.error_rows(conn, arm="v2", days=120)
check(len(rows) == 25, "all settled rows loaded")
check(rows[0]["d"] == DAYS[-1], "error_rows newest first")
check(abs(rows[0]["hi_err"] - (100.0 + (25 % 5) * 10.0 + 200.0)) < 1e-6,
      "hi_err = actual_high - pred_high")
check(rows[0]["lo_err"] < 0, "lo_err negative = lower band too high")
check(rows[0]["attr_key"] == "B" and rows[-1]["attr_key"] == "A",
      "attribute grouping label joined")
check(all(r["attr_direction"] == "up" for r in rows), "direction label collapsed")
check(ra.attributes_by_day(conn)[DAYS[0]]["shichen"] == "午", "shichen kept")

# ------------------------------------------------------------ attribution
att = ra.attribution(rows)
check(att["n"] == 25 and att["enough"], "attribution total + sample gate")
check(att["overall"]["hi_bias"] > 0 and att["overall"]["lo_bias"] < 0,
      "overall bias has the expected sign")
by_a = {r["key"]: r for r in att["by_attribute"]}
check(by_a["B"]["hi_bias"] > by_a["A"]["hi_bias"] + 150,
      "attribute group B has a much larger upper bias")
check(by_a["A"]["enough"] and by_a["B"]["enough"], "both groups above min_group")
check(len(att["by_direction"]) == 1, "direction grouping present")

# ------------------------------------------------------------- fit / bands
train = list(reversed(rows))[:20]          # oldest 20, chronological: 12 A + 8 B
f_group, scope_group = ra.fit(train, "A")
f_global, scope_global = ra.fit(train, "ZZZ")
check(scope_group == "group" and scope_global == "global",
      "group fit used only when enough samples")
check(f_group["hi_med"] < f_global["hi_med"],
      "group fit differs from global fit")
b = ra.bands(P_LO, P_HI, f_global)
check(b["safe_width"] > b["aggressive_width"] > 0,
      "safe band wider than aggressive band")
check(b["safe_lo"] <= b["safe_hi"] and b["aggressive_lo"] <= b["aggressive_hi"],
      "bands ordered")
check(ra.cover(P_LO, P_HI, P_LO, P_HI) == 1.0, "cover full overlap")
check(ra.cover(0.0, 1.0, 2.0, 3.0) == 0.0, "cover no overlap")
check(abs(ra.cover(22000, 22400, 22000, 22800) - 400.0 / 800.0) < 1e-9,
      "cover uses overlap / actual range, same as shadow_forecast")

# -------------------------------------------------------------- T+1 replay
rep = ra.replay(conn, arm="v2", days=120)
check(rep["settled"] == 25, "replay settled count")
check(rep["tested"] == 25 - ra.MIN_TRAIN, "walk-forward starts after MIN_TRAIN")
check(rep["per_day"][0]["d"] == DAYS[ra.MIN_TRAIN],
      "first replayed day uses exactly the earlier days as training")
check(all(x["d"] > DAYS[ra.MIN_TRAIN - 1] for x in rep["per_day"]),
      "no test day precedes its training window")
check(rep["safe"]["samples"] == rep["tested"], "safe band sample count")
check(rep["safe"]["avg_width"] > rep["baseline"]["avg_width"] > rep["aggressive"]["avg_width"],
      "safe > baseline > aggressive average width")
check(rep["safe"]["hit_rate"] >= rep["baseline"]["hit_rate"] >= rep["aggressive"]["hit_rate"],
      "hit rate falls as the band narrows")
check(ra.replay(conn, min_train=100)["tested"] == 0,
      "sample gate: no bands when training samples are short")
check(all(x["scope"] in ("group", "global") for x in rep["per_day"]),
      "fit scope recorded per day")
check(len(rep["shrinks"]) == len(ra.SHRINKS), "whole shrink curve reported")
check(all(s["samples"] == rep["tested"] for s in rep["shrinks"]),
      "each shrink level uses the same walk-forward days")
check(rep["shrinks"][0]["avg_width"] > rep["shrinks"][-1]["avg_width"],
      "band narrows as shrink decreases")
check(rep["shrinks"][0]["hit_rate"] >= rep["shrinks"][-1]["hit_rate"],
      "hit rate falls as shrink tightens")

# ------------------------------------------------------------ no writes
def snapshot(c):
    return {t: [dict(r) for r in c.execute(f"SELECT * FROM {t}").fetchall()]
            for t in ("daily_forecast_shadow", "ziwei_attributes")}


before = snapshot(conn)
ra.error_rows(conn)
ra.attribution(ra.error_rows(conn))
ra.replay(conn)
ra.export_review_csv(ra.error_rows(conn))
check(snapshot(conn) == before, "module is strictly read-only (no row written)")

# -------------------------------------------------------------- csv export
csv_text = ra.export_review_csv(rows)
check(csv_text.startswith("\ufeff"), "BOM for Excel")
lines = csv_text.strip().splitlines()
check(lines[0].lstrip("\ufeff").split(",") == list(ra.REVIEW_COLUMNS), "csv header")
check(len(lines) == 26, "csv one row per settled day")
check(lines[1].endswith(","), "blank note column for self-correction")

# ------------------------------------------------------------------ i18n
for lang in ("zh-Hant", "en"):
    msgs = _MESSAGES[lang]
    for k in ("rv_title", "rv_export", "rv_band_safe", "rv_band_shrink", "ix_err"):
        check(k in msgs, f"i18n {lang}/{k}")
check("{hi}" in _MESSAGES["zh-Hant"]["ix_err"].format(hi=1, lo=2)
      or "1" in _MESSAGES["zh-Hant"]["ix_err"].format(hi=1, lo=2),
      "ix_err formats")

print(f"\nPASS {ok} checks")
