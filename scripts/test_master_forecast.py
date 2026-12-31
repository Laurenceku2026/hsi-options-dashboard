"""Archived daily ranges: typed archive, 17-day seed, read-only comparison."""
from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["HSI_MARKET_DB_PATH"] = os.path.join(
    tempfile.mkdtemp(prefix="hsi-master-"), "market.sqlite3")

from hsi_dashboard import master_forecast as mf  # noqa: E402
from hsi_dashboard import review_attribution as ra  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

ok = 0


def check(cond, label):
    global ok
    assert cond, "FAIL: " + label
    ok += 1
    print("  ok", label)


conn = mf.connect()
conn.executescript("""
CREATE TABLE IF NOT EXISTS daily_forecast_log (
  d TEXT PRIMARY KEY, model TEXT, anchor REAL, pred_high REAL, pred_low REAL,
  pred_close REAL, pred_dir TEXT, features TEXT, captured_at TEXT,
  actual_high REAL, actual_low REAL, actual_close REAL, dir_hit INTEGER,
  range_hit INTEGER, range_cover REAL, close_err REAL, settled_at TEXT);
CREATE TABLE IF NOT EXISTS daily_forecast_shadow (
    d TEXT NOT NULL, arm TEXT NOT NULL, model TEXT NOT NULL,
    anchor REAL, pred_high REAL, pred_low REAL, pred_close REAL,
    pred_dir TEXT, bias REAL, range_pct REAL, features TEXT NOT NULL DEFAULT '{}',
    actual_high REAL, actual_low REAL, actual_close REAL,
    dir_hit INTEGER, range_hit INTEGER, range_cover REAL, close_err REAL,
    captured_at TEXT NOT NULL, settled_at TEXT, PRIMARY KEY (d, arm)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS futu_intraday_snapshot (ts TEXT, d TEXT, spot REAL);
""")

# ------------------------------------------------------------ seed import
seed_path = os.path.join(ROOT, "scripts", "master_forecast_202612.csv")
with open(seed_path, encoding="utf-8") as f:
    parsed = mf.parse_csv(f.read())
check(len(parsed) == 17, "seed CSV parses 17 posts")
n = mf.import_rows(parsed, conn=conn)
check(n == 17 and mf.count(conn) == 17, "all 17 posts imported")
ranged = [r for r in parsed if r["lo"] > 0]
check(len(ranged) == 12, "12 posts have an explicit range")
check(len(parsed) - len(ranged) == 5, "5 posts have no explicit range")
check(all(r["qualifier"] == "none" and r["lo"] == 0 for r in parsed if not r["lo"]),
      "no-range posts are explicitly qualifier=none")
check(all(r["hi"] > r["lo"] for r in ranged), "all ranges ordered")
check({r["d"] for r in parsed} >= {"20261201", "20261223"}, "seed spans 12/1 - 12/23")
check(all(r["source"] == mf.DEFAULT_SOURCE for r in parsed), "single tagged source")
check(all(r["raw_text"] for r in parsed), "every row keeps its raw text")

# ------------------------------------------------------------- validation
check(mf.normalize_row(d="2026-12-23")["d"] == "20261223",
      "separated date normalized to YYYYMMDD")
for bad, label in [
    ({"d": "2026122"}, "reject short date"),
    ({"d": "20261224", "lo": 22500, "hi": 22200}, "reject hi <= lo"),
    ({"d": "20261224", "lo": 22000}, "reject one-sided range"),
    ({"d": "20261224", "qualifier": "explicit"}, "reject qualifier without a range"),
    ({"d": "20261224", "qualifier": "bogus"}, "reject unknown qualifier"),
    ({"d": "20261224", "lo": 22000, "hi": 22500, "pattern_tags": "made_up"},
     "reject unknown pattern tag"),
]:
    try:
        mf.normalize_row(**bad)
        raise AssertionError("should have failed: " + label)
    except ValueError:
        check(True, label)
r = mf.normalize_row(d="20261224", lo=22200, hi=22500, qualifier="explicit",
                     pattern_tags="value_area|abx", raw_text="測試")
check(r["pattern_tags"] == "value_area,abx", "pipe-separated tags normalized")

# -------------------------------------------------------------- CSV round trip
rows = mf.list_rows(conn)
text = mf.export_csv(rows)
check(text.startswith("\ufeff"), "export has BOM")
back = mf.parse_csv(text)
check(len(back) == 17, "export -> parse round trip keeps all rows")
check({x["d"]: x["lo"] for x in back} == {x["d"]: x["lo"] for x in parsed},
      "ranges survive the round trip")
tpl = mf.parse_csv(mf.template_csv())
check(len(tpl) == 1 and tpl[0]["hi"] > tpl[0]["lo"], "template parses")

# ------------------------------------------------------------ pattern stats
stats = mf.pattern_stats(rows)
check(stats and stats[0]["count"] == 17, "most frequent move appears in all 17 posts")
check({s["pattern"] for s in stats} <= set(mf.PATTERNS), "stats use the closed tag set")

# ------------------------------------------------- bilingual pattern glossary
check(set(mf.PATTERN_INFO) == set(mf.PATTERNS), "every move has a bilingual entry")
gl = mf.pattern_glossary("zh-Hant")
check(len(gl) == len(mf.PATTERNS), "glossary lists the whole closed set")
check(all(set(x) == {"tag", "label", "desc"} for x in gl),
      "glossary has no count column")
check(all(x["label"] and x["desc"] for x in gl), "every tag has a Chinese name and note")
check(all(x["label"] and x["desc"] for x in mf.pattern_glossary("en")),
      "English glossary is complete")
check(mf.pattern_label("ichimoku") == "雲圖（一目均衡表）"
      and "Ichimoku" in mf.pattern_label("ichimoku", "en"),
      "pattern labels switch with language")
check(mf.pattern_label("unknown_tag") == "unknown_tag", "unknown tag degrades safely")
check(not any("原文" in x["desc"] for x in gl)
      and not any("original" in x["desc"].lower() for x in mf.pattern_glossary("en")),
      "glossary never refers to a source document")

# ---------------------------------------------------------------- comparison
# 4 overlapping days: master/app/shadow bands vs settled actuals.
DAYS = ["20261216", "20261217", "20261218", "20261221"]
master = {x["d"]: x for x in parsed}
for i, d in enumerate(DAYS):
    m = master[d]
    conn.execute("INSERT INTO daily_forecast_log (d, model, pred_low, pred_high) VALUES (?,?,?,?)",
                 (d, "v1", m["lo"] - 100, m["hi"] + 100))
    conn.execute(
        """INSERT INTO daily_forecast_shadow
           (d, arm, model, pred_low, pred_high, actual_low, actual_high,
            range_hit, dir_hit, range_cover, captured_at, settled_at)
           VALUES (?, 'v2', 'v2-night-anchor', ?, ?, ?, ?, 1, 1, 1.0, ?, ?)""",
        (d, m["lo"] + 20, m["hi"] - 20, m["lo"] + 10, m["hi"] - 10,
         d + "T09:16:00", d + "T16:30:00"))
conn.commit()


def snapshot(c):
    return {t: [dict(r) for r in c.execute(f"SELECT * FROM {t}").fetchall()]
            for t in ("master_forecast", "daily_forecast_log", "daily_forecast_shadow")}


before = snapshot(conn)
cmp = mf.compare(conn)
check(snapshot(conn) == before, "compare() is strictly read-only")
check(cmp["overlap"] == 4, "all 4 overlapping days compared")
check(cmp["master"]["samples"] == 4 and cmp["app_v1"]["samples"] == 4
      and cmp["shadow_v2"]["samples"] == 4, "all three sources have 4 samples")
check(cmp["enough"] is False, "4 days is below the 10-day sample gate")
check(cmp["proxies"] == 0, "settled actuals used, no intraday proxy")
check(cmp["app_v1"]["avg_width"] > cmp["master"]["avg_width"] > cmp["shadow_v2"]["avg_width"],
      "average widths ordered as constructed")
check(cmp["master"]["hit_rate"] == 1.0, "master band covers its own constructed actuals")
check(all(abs(x["master_cover"] - ra.cover(x["master_lo"], x["master_hi"],
                                           x["actual_low"], x["actual_high"])) < 1e-9
          for x in cmp["per_day"]), "cover uses the same overlap definition as shadow_forecast")

# proxy fallback: a day with a master range but no settled row
conn.execute("DELETE FROM daily_forecast_shadow WHERE d='20261218'")
conn.execute("INSERT INTO daily_forecast_log (d, model, pred_low, pred_high) VALUES (?,?,?,?)",
             ("20261222", "v1", 21900, 22400))
for ts, spot in [("202612220930", 22000), ("202612221500", 22300)]:
    conn.execute("INSERT INTO futu_intraday_snapshot (ts, d, spot) VALUES (?,?,?)",
                 (ts, "20261222", spot))
conn.commit()
cmp2 = mf.compare(conn)
check(cmp2["overlap"] == 4 and cmp2["proxies"] == 1,
      "one day falls back to the intraday proxy and is counted")
check(any(x["proxy"] and x["d"] == "20261222" for x in cmp2["per_day"]),
      "proxy day is flagged in per_day")

# --------------------------------------------- manual entry & source selector
check(mf.sources(conn) == [mf.DEFAULT_SOURCE], "one source listed for the selector")
before_n = mf.compare(conn)["overlap"]
conn.execute(
    """INSERT INTO daily_forecast_shadow
       (d, arm, model, actual_low, actual_high, captured_at, settled_at)
       VALUES ('20261224','v2','v2-night-anchor',22380,22520,
               '20261224T09:16:00','20261224T16:30:00')""")
conn.commit()
mf.add_forecast(d="20261224", source=mf.DEFAULT_SOURCE, lo=22300, hi=22600,
                qualifier="explicit", pattern_tags="value_area,abx",
                raw_text="手動錄入測試", conn=conn)
check(mf.count(conn) == 18, "manual entry adds a row")
check(mf.compare(conn)["overlap"] == before_n + 1,
      "manual entry immediately enters the comparison")
check(any(x["d"] == "20261224" for x in mf.compare(conn)["per_day"]),
      "new day appears in per_day")
mf.add_forecast(d="20261224", source=mf.DEFAULT_SOURCE, lo=22350, hi=22550,
                qualifier="explicit", conn=conn)
check(mf.count(conn) == 18, "same date+source upserts instead of duplicating")
row = [r for r in mf.list_rows(conn) if r["d"] == "20261224"][0]
check(row["lo"] == 22350 and row["hi"] == 22550, "correction takes effect")
mf.add_forecast(d="20261224", source="manual_alt", lo=22000, hi=22900,
                qualifier="explicit", conn=conn)
check(set(mf.sources(conn)) == {mf.DEFAULT_SOURCE, "manual_alt"},
      "new source appears in the selector")
check(all(x["d"] != "20261224" or x["master_lo"] == 22350
          for x in mf.compare(conn)["per_day"]),
      "default comparison ignores the other source")
alt = mf.compare(conn, source="manual_alt")
check(alt["overlap"] == 1 and alt["master"]["samples"] == 1,
      "switching the selector compares the new source")

# The UI shows no source selector: source=None compares every row in scope.
free = mf.compare(conn, source=None)
check(free["source"] is None, "source=None is recorded in the result")
check(free["overlap"] >= max(mf.compare(conn)["overlap"], alt["overlap"]),
      "source=None covers every archived source")
check(len({x["d"] for x in free["per_day"]}) == free["overlap"],
      "still one row per day with no source filter")
free_a = mf.compare(conn, source=None, owner="alice@example.com")
check(all(x["owner"] in ("", "alice@example.com") for x in free_a["per_day"]),
      "source=None still respects account isolation")

# ------------------------------- fixed moves as a settable comparison filter
pre_tags = snapshot(conn)
tag_any = mf.compare(conn, source=None, tags=["fvg"])
check(tag_any["overlap"] == 1 and tag_any["per_day"][0]["d"] == "20261216",
      "ANY filter keeps just the day carrying that move")
check(tag_any["tags"] == ["fvg"] and tag_any["tag_mode"] == "any",
      "filter state is recorded in the result")
check(mf.compare(conn, source=None, tags=["vhsi"])["overlap"] == 2,
      "ANY filter can match several days")
check(mf.compare(conn, source=None, tags=["poc"])["overlap"] == 0,
      "a move with no comparable day yields an empty result")
tag_all = mf.compare(conn, source=None, tags=["ichimoku", "abx"], tag_mode="all")
check(tag_all["overlap"] == 4, "ALL filter keeps days carrying every selected move")
check(mf.compare(conn, source=None, tags=["ichimoku", "fvg"], tag_mode="all")["overlap"] == 1,
      "ALL filter is stricter than ANY")
check(mf.compare(conn, source=None, tags=["fvg", "vhsi"], tag_mode="all")["overlap"] == 0,
      "contradictory ALL combination is empty")
check(mf.compare(conn, source=None, tags=[])["overlap"] == free["overlap"],
      "empty selection is exactly the unfiltered comparison")
check(mf.compare(conn, source=None, tags=["bogus_tag"])["overlap"] == 0,
      "unknown tag matches nothing")
check(snapshot(conn) == pre_tags, "tag filtering is strictly read-only")

bd = mf.pattern_breakdown(free)
tags_seen = {x["tag"] for x in bd}
check(tags_seen <= set(mf.PATTERNS), "breakdown uses only the closed move set")
check({x["tag"]: x["days"] for x in bd}.get("ichimoku") == 4,
      "breakdown counts one day per move")
check({x["tag"]: x["days"] for x in bd}.get("fvg") == 1,
      "rare moves get their own small group")
check(sum(x["days"] for x in bd) >= free["overlap"],
      "a day with several moves is counted in each group (never add rows up)")
check(all(0.0 <= x["hit_rate"] <= 1.0 and 0.0 <= x["avg_cover"] <= 1.0
          and x["avg_width"] > 0 for x in bd),
      "breakdown uses the same cover / width scoring")
check(not any(x["sample_ok"] for x in bd),
      "groups under 5 days are flagged as insufficient")
check(mf.pattern_breakdown({"per_day": []}) == [], "empty comparison has no breakdown")
check(mf.pattern_breakdown({"per_day": [
    {"pattern_tags": "bogus_tag,ichimoku", "master_cover": 0.9,
     "master_lo": 1, "master_hi": 2}]})[0]["tag"] == "ichimoku",
      "unknown tags are ignored by the breakdown")

# ------------------------------------------------------------------- i18n
for lang in ("zh-Hant", "en"):
    for k in ("mf_title", "mf_compare_title", "mf_note", "mf_template",
              "mf_form_title", "mf_form_note", "mf_date",
              "mf_qualifier", "mf_lo", "mf_hi", "mf_centre", "mf_patterns",
              "mf_raw", "mf_note_input", "mf_save", "mf_saved",
              "mf_scope", "mf_scope_mine", "mf_scope_all", "mf_scope_note",
              "mf_col_owner", "mf_public", "mf_owner_stats",
              "mf_admin_no_account", "mf_n_rows", "mf_pattern_title",
              "mf_pattern_note", "mf_pattern_tag", "mf_pattern_name",
              "mf_pattern_desc", "mf_tag_filter", "mf_tag_mode",
              "mf_tag_mode_any", "mf_tag_mode_all", "mf_tag_filter_note",
              "mf_tag_breakdown_title", "mf_tag_breakdown_empty",
              "mf_tag_sample_ok", "mf_tag_yes", "mf_tag_no",
              "mf_tag_breakdown_note", "fbt_tag_title", "fbt_tag_hint",
              "fbt_tag_days", "fbt_tag_hit", "fbt_tag_cover", "fbt_tag_width",
              "fbt_tag_empty", "fbt_tag_note"):
        check(k in _MESSAGES[lang], f"i18n {lang}/{k}")
    check("mf_n_posts" not in _MESSAGES[lang], f"i18n {lang} drops the case count")
    check("mf_pattern_count" not in _MESSAGES[lang], f"i18n {lang} drops the count column")
    for gone in ("mf_source", "mf_source_pick", "mf_source_note"):
        check(gone not in _MESSAGES[lang], f"i18n {lang} hides the source selector")
    check("判市要貼" not in "".join(_MESSAGES[lang][k] for k in
                                    ("mf_caption", "mf_note", "mf_pattern_note")),
          f"i18n {lang} has no case-specific wording")

# ------------------------------------------------- per-account isolation
PUB = mf.count(conn)                     # shared seed rows (owner='')
A, B = "alice@example.com", "bob@example.com"
mf.add_forecast(owner=A, d="20261224", source="acct_a", lo=22100, hi=22400,
                qualifier="explicit", conn=conn)
mf.add_forecast(owner=B, d="20261224", source="acct_b", lo=22000, hi=22500,
                qualifier="explicit", conn=conn)
check(mf.count(conn) == PUB, "default scope sees shared rows only")
check(mf.count(conn, owner=A) == PUB + 1, "A sees shared + own")
check(mf.count(conn, owner=B) == PUB + 1, "B sees shared + own")
check(mf.count(conn, all_owners=True) == PUB + 2, "admin overview sees all rows")
la, lb = mf.list_rows(conn, owner=A), mf.list_rows(conn, owner=B)
check(not any(r["owner"] == B for r in la)
      and not any(r["owner"] == A for r in lb), "accounts cannot see each other")
check(sum(1 for r in la if not r["owner"]) == PUB, "shared seed visible to A")
check(set(mf.sources(conn, owner=A)) == set(mf.sources(conn)) | {"acct_a"},
      "A's source selector has own + shared")
check(set(mf.sources(conn, owner=B)) == set(mf.sources(conn)) | {"acct_b"},
      "B's source selector has own + shared")
check({"acct_a", "acct_b", mf.DEFAULT_SOURCE} <= set(mf.sources(conn, all_owners=True)),
      "overview lists every source")
check(mf._owner_clause("", False, True)[1] == ("",), "owner clause for shared scope")

ca = mf.compare(conn, source="acct_a", owner=A)
cb = mf.compare(conn, source="acct_b", owner=B)
check(ca["overlap"] == 1 and cb["overlap"] == 1, "each account compares its own row")
check(ca["per_day"][0]["master_lo"] == 22100
      and cb["per_day"][0]["master_lo"] == 22000, "own band used in comparison")
check(mf.compare(conn, source="acct_a", owner=B)["overlap"] == 0,
      "B cannot compare A's private source")
check(ca["owner"] == A and ca["all_owners"] is False, "compare records its scope")

# An account's own row overrides the shared seed on the same (d, source).
mf.add_forecast(owner=A, d="20261224", source=mf.DEFAULT_SOURCE,
                lo=21000, hi=23000, qualifier="explicit", conn=conn)
cd = mf.compare(conn, source=mf.DEFAULT_SOURCE, owner=A)
check(sum(1 for x in cd["per_day"] if x["d"] == "20261224") == 1,
      "one row per day, never double-counted")
check(any(x["d"] == "20261224" and x["master_lo"] == 21000 and x["owner"] == A
          for x in cd["per_day"]), "own row overrides shared seed")
cb2 = mf.compare(conn, source=mf.DEFAULT_SOURCE, owner=B)
brow = [x for x in cb2["per_day"] if x["d"] == "20261224"][0]
check(brow["owner"] == "" and brow["master_lo"] == 22350,
      "B still sees the untouched shared seed row")
check(mf.compare(conn, source=mf.DEFAULT_SOURCE, all_owners=True)["overlap"]
      == cd["overlap"], "overview comparison stays one-per-day")

check(mf.delete_row(conn, d="20261224", source="acct_a", owner=B) == 0,
      "wrong owner deletes nothing")
check(mf.count(conn, owner=A) == PUB + 2, "A's rows intact")
check(mf.delete_row(conn, d="20261224", source="acct_a", owner=A) == 1,
      "owner can delete own row")
oc = {x["owner"]: x["n"] for x in mf.owner_counts(conn)}
check(oc.get(A) == 1 and oc.get(B) == 1 and oc.get("") == PUB,
      "owner_counts breakdown")
csv_all = mf.export_csv(mf.list_rows(conn, all_owners=True), with_owner=True)
check(csv_all.splitlines()[0].endswith(",owner"), "admin export includes owner column")
check(not mf.export_csv(la).splitlines()[0].endswith(",owner"),
      "normal export keeps the original columns")

print(f"\nPASS {ok} checks")
