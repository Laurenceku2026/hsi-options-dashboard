"""Externally recorded daily ranges: typed archive + read-only comparison.

A closed, typed store for user-supplied daily range calls.  Only rows that
state an explicit trading range are given ``lo``/``hi``; rows that only quote
support / resistance / value areas are kept with ``lo=0`` so they can never be
mistaken for a daily limit.  Every row keeps its ``raw_text`` and a
``qualifier`` so a hand-entered number stays auditable.

Research only: this module never writes ``daily_forecast_log``, never changes a
trading rule and never produces a new forecast.  ``compare()`` is a same-period
side-by-side of already published / already settled numbers, not a
walk-forward test and not a promotion criterion.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence
from zoneinfo import ZoneInfo

from . import hkex_daily, review_attribution

DEFAULT_SOURCE = "ariel_pdf_202612"
PUBLIC_OWNER = ""          # legacy 17-row seed: visible to every Pro account, read-only
CSV_COLUMNS = ("d", "source", "lo", "hi", "centre", "qualifier",
               "pattern_tags", "raw_text", "note")

# Fixed "moves" repeatedly used in the posts.  Kept as a small closed set so a
# tag is a classification, never a generated number or a trading rule.
PATTERNS = ("value_area", "poc", "ichimoku", "abx", "vhsi",
            "macro_event", "framework", "fvg", "divergence")
QUALIFIERS = ("explicit", "approx_xx", "value_area", "none")

# Bilingual glossary.  The tags are short English storage keys (DB / CSV);
# the labels below are what the UI shows so a Chinese reader can pick a move.
PATTERN_INFO = {
    "value_area": {
        "zh": "價值區（四度空間）", "en": "Value area (Market Profile)",
        "zh_desc": "以成交密集區（價值區）定支持與阻力，判斷價格在哪個區域被承接。",
        "en_desc": "Support/resistance read from the volume value area.",
    },
    "poc": {
        "zh": "POC 主要成交價", "en": "POC (Point of Control)",
        "zh_desc": "價值區內成交最集中的價位，常用作短線多空分界。",
        "en_desc": "Price with the heaviest traded volume in the value area.",
    },
    "ichimoku": {
        "zh": "雲圖（一目均衡表）", "en": "Ichimoku cloud",
        "zh_desc": "以雲層上／下緣（雲頂／雲底）定區間與趨勢方向。",
        "en_desc": "The cloud (top/bottom) used for range and trend context.",
    },
    "abx": {
        "zh": "A/B/X 主動買賣分類", "en": "A/B/X flow split",
        "zh_desc": "把當日成交拆成主動買／主動賣／中性，屬流量，與 OIC 存量不可相加。",
        "en_desc": "Aggressive buy / sell / neutral flow; never added to OIC stock.",
    },
    "vhsi": {
        "zh": "VHSI 波幅指數", "en": "VHSI volatility index",
        "zh_desc": "以恆指波幅指數判斷區間收縮或擴張。",
        "en_desc": "HK volatility index for range contraction / expansion.",
    },
    "macro_event": {
        "zh": "重要消息／數據公佈", "en": "Macro event / data release",
        "zh_desc": "重要消息或數據公佈前後，波動與假突破風險較高的日子。",
        "en_desc": "Flags days with scheduled news or data risk.",
    },
    "framework": {
        "zh": "結構／框架判斷", "en": "Structural framework",
        "zh_desc": "以整體結構描述當日框架，例如合理區間、初段範圍等。",
        "en_desc": "Overall framing such as a reasonable range or an opening range.",
    },
    "fvg": {
        "zh": "FVG 公允值缺口", "en": "FVG (Fair Value Gap)",
        "zh_desc": "4 小時圖上的公允值缺口，用作回補與支阻參考。",
        "en_desc": "4-hour fair value gap used as a support/resistance reference.",
    },
    "divergence": {
        "zh": "背馳／好淡分歧", "en": "Divergence",
        "zh_desc": "價格與技術／成交結構不一致，或「好淡爭持」的分歧狀態。",
        "en_desc": "Price disagreeing with the technical / volume structure.",
    },
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS master_forecast (
    d TEXT NOT NULL,
    source TEXT NOT NULL,
    lo REAL NOT NULL DEFAULT 0,
    hi REAL NOT NULL DEFAULT 0,
    centre REAL NOT NULL DEFAULT 0,
    qualifier TEXT NOT NULL DEFAULT 'none',
    pattern_tags TEXT NOT NULL DEFAULT '',
    raw_text TEXT NOT NULL DEFAULT '',
    note TEXT DEFAULT '',
    owner TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (d, source, owner)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_master_fc_day ON master_forecast (d);
"""


def connect():
    conn = hkex_daily.connect()
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds")


def _owner_clause(owner: str, all_owners: bool = False,
                  include_public: bool = True) -> tuple:
    """SQL fragment + args restricting rows to one account (plus shared seed).

    ``all_owners`` is the admin overview; ``include_public`` keeps the legacy
    seed visible to every Pro account without making it writable by them.
    """
    if all_owners:
        return "", ()
    owners = list(dict.fromkeys([owner or PUBLIC_OWNER]
                                + ([PUBLIC_OWNER] if include_public else [])))
    return " AND owner IN (" + ",".join("?" for _ in owners) + ")", tuple(owners)


def normalize_row(d, source=DEFAULT_SOURCE, lo=0.0, hi=0.0, centre=0.0,
                  qualifier="none", pattern_tags="", raw_text="", note="") -> Dict[str, Any]:
    """Validate one row; never guess a missing label or fill a missing range."""
    day = "".join(ch for ch in str(d or "") if ch.isdigit())
    if len(day) != 8:
        raise ValueError("date must be YYYYMMDD")
    try:
        low, high, mid = float(lo or 0), float(hi or 0), float(centre or 0)
    except (TypeError, ValueError):
        raise ValueError("lo/hi/centre must be numeric")
    if low < 0 or high < 0 or mid < 0:
        raise ValueError("points must be >= 0")
    if low and high and high <= low:
        raise ValueError("hi must be > lo")
    if (low and not high) or (high and not low):
        raise ValueError("lo and hi must be given together, or both 0")
    q = str(qualifier or "none").strip()
    if q not in QUALIFIERS:
        raise ValueError("unknown qualifier")
    if not low and q != "none":
        raise ValueError("a row without a range must have qualifier 'none'")
    tags = [t.strip() for t in str(pattern_tags or "").replace("|", ",").split(",")
            if t.strip()]
    bad = [t for t in tags if t not in PATTERNS]
    if bad:
        raise ValueError("unknown pattern tags: " + ",".join(bad))
    return {"d": day, "source": str(source or DEFAULT_SOURCE).strip(),
            "lo": low, "hi": high, "centre": mid, "qualifier": q,
            "pattern_tags": ",".join(tags), "raw_text": str(raw_text or "").strip(),
            "note": str(note or "").strip()}


def parse_csv(text: str) -> List[Dict[str, Any]]:
    """Return normalized rows; malformed rows are skipped, never guessed."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        return []
    heads = [h.strip().lower() for h in reader.fieldnames]
    if "d" not in heads:
        raise ValueError("CSV missing column: d")
    out: List[Dict[str, Any]] = []
    for raw in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        try:
            out.append(normalize_row(**{k: row.get(k, "") for k in CSV_COLUMNS}))
        except ValueError:
            continue
    return out


def import_rows(rows: Iterable[Dict[str, Any]], *, owner: str = "", conn=None) -> int:
    own = conn is None
    c = conn or connect()
    n = 0
    try:
        for r in rows:
            c.execute(
                """INSERT INTO master_forecast
                       (d, source, lo, hi, centre, qualifier, pattern_tags,
                        raw_text, note, owner, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(d, source, owner) DO UPDATE SET
                       lo=excluded.lo, hi=excluded.hi, centre=excluded.centre,
                       qualifier=excluded.qualifier,
                       pattern_tags=excluded.pattern_tags,
                       raw_text=excluded.raw_text, note=excluded.note,
                       created_at=excluded.created_at""",
                (r["d"], r["source"], r["lo"], r["hi"], r["centre"],
                 r["qualifier"], r["pattern_tags"], r["raw_text"],
                 r.get("note", ""), owner, _now()))
            n += 1
        c.commit()
        return n
    finally:
        if own:
            c.close()


def add_forecast(*, owner: str = "", conn=None, **fields) -> int:
    return import_rows([normalize_row(**fields)], owner=owner, conn=conn)


def list_rows(conn, *, owner: str = "", limit: int = 500,
              all_owners: bool = False, include_public: bool = True) -> List[Dict[str, Any]]:
    clause, args = _owner_clause(owner, all_owners, include_public)
    sql = ("SELECT d, source, lo, hi, centre, qualifier, pattern_tags, "
           "raw_text, note, owner, created_at FROM master_forecast WHERE 1=1"
           + clause + " ORDER BY d DESC, source, owner LIMIT ?")
    return [dict(r) for r in conn.execute(sql, args + (int(limit),)).fetchall()]


def sources(conn, *, owner: str = "", all_owners: bool = False,
            include_public: bool = True) -> List[str]:
    """Distinct source labels available for the comparison selector."""
    clause, args = _owner_clause(owner, all_owners, include_public)
    try:
        return [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT source FROM master_forecast WHERE 1=1" + clause
            + " ORDER BY source", args).fetchall()]
    except Exception:  # noqa: BLE001 - table may not exist on a fresh box
        return []


def count(conn, *, owner: str = "", all_owners: bool = False,
          include_public: bool = True) -> int:
    clause, args = _owner_clause(owner, all_owners, include_public)
    return int(conn.execute(
        "SELECT COUNT(*) FROM master_forecast WHERE 1=1" + clause, args).fetchone()[0])


def owner_counts(conn, *, all_owners: bool = True) -> List[Dict[str, Any]]:
    """How many rows each account holds - admin overview only."""
    try:
        return [{"owner": str(r[0] or ""), "n": int(r[1]), "ranged": int(r[2])}
                for r in conn.execute(
                    "SELECT owner, COUNT(*), SUM(lo>0 AND hi>0) "
                    "FROM master_forecast GROUP BY owner ORDER BY COUNT(*) DESC").fetchall()]
    except Exception:  # noqa: BLE001
        return []


def delete_row(conn, *, d, source, owner: str = "") -> int:
    cur = conn.execute("DELETE FROM master_forecast WHERE d=? AND source=? AND owner=?",
                       (str(d), str(source), owner))
    conn.commit()
    return int(cur.rowcount)


def export_csv(rows: Iterable[Dict[str, Any]], *, with_owner: bool = False) -> str:
    cols = tuple(CSV_COLUMNS) + (("owner",) if with_owner else ())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        w.writerow([r.get(k, "") for k in cols])
    return "\ufeff" + buf.getvalue()


def template_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_COLUMNS)
    w.writerow(["20261224", DEFAULT_SOURCE, 22200, 22500, 22350, "explicit",
                "value_area,abx", "當日判斷：22200-22500", "手動修正後可重新上傳"])
    return buf.getvalue()


def pattern_label(tag: str, lang: str = "zh-Hant") -> str:
    """Human-readable name for a storage tag (never changes the stored value)."""
    info = PATTERN_INFO.get(tag)
    if not info:
        return tag
    return info["en"] if lang == "en" else info["zh"]


def pattern_glossary(lang: str = "zh-Hant") -> List[Dict[str, str]]:
    """The closed tag set as an introduction for the entry form's multi-select.

    Deliberately no counts: this is a guide to the choices, not a statistic.
    """
    zh = lang != "en"
    return [{"tag": p,
             "label": info["zh"] if zh else info["en"],
             "desc": info["zh_desc"] if zh else info["en_desc"]}
            for p, info in PATTERN_INFO.items() if p in PATTERNS]


def pattern_stats(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Internal frequency helper (kept for tests); the UI no longer shows counts."""
    freq: Dict[str, int] = {}
    for r in rows:
        for t in str(r.get("pattern_tags") or "").split(","):
            if t.strip():
                freq[t.strip()] = freq.get(t.strip(), 0) + 1
    return [{"pattern": k, "count": v} for k, v in
            sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))]


def _rate(acc: Dict[str, float]) -> Dict[str, Any]:
    n = int(acc["n"])
    return {"samples": n, "hit_rate": (acc["hit"] / n) if n else None,
            "avg_cover": (acc["cover_sum"] / n) if n else None,
            "avg_width": (acc["width_sum"] / n) if n else None}


def _matches_tags(raw: Any, picked: Sequence[str], mode: str) -> bool:
    """Closed-set AND / OR match on a row's ``pattern_tags``."""
    have = {x.strip() for x in str(raw or "").split(",") if x.strip()}
    return (all(x in have for x in picked) if mode == "all"
            else any(x in have for x in picked))


def compare(conn, *, source: Optional[str] = DEFAULT_SOURCE, days: int = 120,
            owner: str = "", all_owners: bool = False,
            tags: Optional[Sequence[str]] = None,
            tag_mode: str = "any") -> Dict[str, Any]:
    """Side-by-side of archived range / production v1 / research v2 vs actuals.

    Uses ``review_attribution.cover`` (same overlap definition as
    ``shadow_forecast.settle``) and the same 0.80 hit threshold.  Read-only:
    a same-period comparison, not a walk-forward test.  Scoped to one account
    plus the shared seed; ``all_owners`` is the admin overview.  ``source=None``
    drops the source filter and compares every archived row in that scope, one
    row per day - the UI default now that users enter their own calls.
    ``tags`` / ``tag_mode`` additionally filter by the closed set of fixed
    moves stored in ``pattern_tags``; they never change the scoring rules.
    """
    picked = tuple(str(x).strip() for x in (tags or ()) if str(x).strip())
    mode = "all" if str(tag_mode) == "all" else "any"
    out: Dict[str, Any] = {"source": source, "owner": owner,
                           "all_owners": all_owners, "tags": list(picked),
                           "tag_mode": mode, "overlap": 0, "per_day": [],
                           "master": {}, "app_v1": {}, "shadow_v2": {},
                           "enough": False, "min_samples": 10}
    clause, clause_args = _owner_clause(owner, all_owners, True)
    try:
        sql = ("SELECT * FROM master_forecast WHERE lo>0 AND hi>0"
               + (" AND source=?" if source is not None else "")
               + clause + " ORDER BY d, CASE WHEN owner=? THEN 0 ELSE 1 END, owner")
        args = ((source,) if source is not None else ()) + clause_args + (PUBLIC_OWNER,)
        m = [dict(r) for r in conn.execute(sql, args).fetchall()]
    except Exception:  # noqa: BLE001 - table may not exist on a fresh box
        return out
    if picked:
        m = [r for r in m if _matches_tags(r.get("pattern_tags"), picked, mode)]
    if not m:
        return out
    # One day counts once: an account's own row overrides the shared seed.
    by_day: Dict[str, Dict[str, Any]] = {}
    for r in m:
        by_day[str(r["d"])] = r
    m = [by_day[k] for k in sorted(by_day)]
    acc = {k: {"n": 0, "hit": 0, "cover_sum": 0.0, "width_sum": 0.0}
           for k in ("master", "app_v1", "shadow_v2")}
    for r in m[-int(days):]:
        d = str(r["d"])
        # Settled actuals first; fall back to the 5-minute snapshot proxy and
        # mark it, so a proxy is never silently treated as a settled value.
        real = conn.execute(
            "SELECT actual_low, actual_high FROM daily_forecast_shadow "
            "WHERE d=? AND arm='v2' AND settled_at IS NOT NULL "
            "AND actual_low>0 AND actual_high>0", (d,)).fetchone()
        proxy = False
        if real is None:
            real = conn.execute(
                "SELECT MIN(spot) lo, MAX(spot) hi FROM futu_intraday_snapshot "
                "WHERE d=? AND spot>0 HAVING COUNT(*)>0", (d,)).fetchone()
            proxy = True
        if real is None:
            continue
        a_lo, a_hi = float(real[0]), float(real[1])
        if a_hi <= a_lo:
            continue
        bands: Dict[str, Optional[tuple]] = {"master": (float(r["lo"]), float(r["hi"]))}
        v1 = conn.execute("SELECT pred_low, pred_high FROM daily_forecast_log WHERE d=?",
                          (d,)).fetchone()
        bands["app_v1"] = (float(v1[0]), float(v1[1])) if v1 and v1[0] and v1[1] else None
        v2 = conn.execute(
            "SELECT pred_low, pred_high FROM daily_forecast_shadow "
            "WHERE d=? AND arm='v2'", (d,)).fetchone()
        bands["shadow_v2"] = (float(v2[0]), float(v2[1])) if v2 and v2[0] and v2[1] else None
        cur: Dict[str, Any] = {"d": d, "actual_low": a_lo, "actual_high": a_hi,
                               "proxy": proxy, "qualifier": r["qualifier"],
                               "pattern_tags": str(r.get("pattern_tags") or ""),
                               "owner": r.get("owner") or PUBLIC_OWNER}
        for k, b in bands.items():
            if not b:
                cur[k + "_cover"] = None
                continue
            c = review_attribution.cover(b[0], b[1], a_lo, a_hi)
            a = acc[k]
            a["n"] += 1
            a["hit"] += 1 if c >= review_attribution.COVER_HIT else 0
            a["cover_sum"] += c
            a["width_sum"] += abs(b[1] - b[0])
            cur[k + "_cover"] = c
            cur[k + "_lo"], cur[k + "_hi"] = b[0], b[1]
        out["per_day"].append(cur)
    out["overlap"] = len(out["per_day"])
    for k in acc:
        out[k] = _rate(acc[k])
    out["enough"] = out["overlap"] >= out["min_samples"]
    out["proxies"] = sum(1 for x in out["per_day"] if x["proxy"])
    return out


def pattern_breakdown(cmp: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Per-move hit / cover / width stats from ONE ``compare`` result.

    Pure arithmetic, no DB access and no re-scoring: a day contributes to each
    of its tags with exactly the same ``master_cover`` the comparison used.
    Tags outside the closed ``PATTERNS`` set are ignored.  Small groups are
    flagged so the UI can say "not enough days" instead of implying an edge.
    """
    buckets: Dict[str, Dict[str, float]] = {}
    for day in cmp.get("per_day") or []:
        cover = day.get("master_cover")
        tags = {x.strip() for x in str(day.get("pattern_tags") or "").split(",")
                if x.strip()}
        for tag in tags:
            if tag not in PATTERNS:
                continue
            b = buckets.setdefault(tag, {"days": 0.0, "rated": 0.0,
                                         "hit": 0.0, "cover": 0.0,
                                         "width": 0.0, "proxy": 0.0})
            b["days"] += 1
            b["proxy"] += 1 if day.get("proxy") else 0
            if cover is None:
                continue
            b["rated"] += 1
            b["hit"] += 1 if float(cover) >= review_attribution.COVER_HIT else 0
            b["cover"] += float(cover)
            lo, hi = day.get("master_lo"), day.get("master_hi")
            if lo is not None and hi is not None:
                b["width"] += abs(float(hi) - float(lo))
    out: List[Dict[str, Any]] = []
    for tag in PATTERNS:
        b = buckets.get(tag)
        if not b or not b["days"]:
            continue
        n = b["rated"]
        out.append({"tag": tag, "days": int(b["days"]),
                    "hit_rate": (b["hit"] / n) if n else None,
                    "avg_cover": (b["cover"] / n) if n else None,
                    "avg_width": (b["width"] / n) if n else None,
                    "proxies": int(b["proxy"]),
                    "sample_ok": b["days"] >= 5})
    return out
