"""Top-20 financial news for the dashboard (Hong Kong / Mainland China / US).

Why these sources
-----------------
The dashboard runs on a mainland Aliyun ECS.  Google News RSS, Yahoo Finance
and Reuters are unreachable from there, so the feed uses sources that were
verified reachable:

* AAStocks ``getaafnnews.ashx`` JSON feeds (English, Hong Kong market news);
* Eastmoney ``getNewsByColumns`` / ``getFastNewsList`` JSON APIs (Chinese,
  mainland + global markets).

English headlines are translated to Traditional Chinese with the same
DeepSeek key used by the AI insight.  Fetch results AND translations are
stored in one JSON snapshot behind a cross-process flock, so N browser
sessions never cause N fetches or N translation calls.

The module deliberately avoids importing Streamlit: the parsers and cache are
unit-testable offline, and the fetch layer can be run from a plain script.
"""
from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows dev boxes
    fcntl = None  # type: ignore[assignment]

NEWS_LIMIT = 20
SNAPSHOT_TTL = float(os.environ.get("HSI_NEWS_TTL", "300"))
FETCH_TIMEOUT = float(os.environ.get("HSI_NEWS_FETCH_TIMEOUT", "8"))
LLM_TIMEOUT = float(os.environ.get("HSI_NEWS_LLM_TIMEOUT", "30"))
TRANSLATE_BATCH = 5
# Diagnostic only: why the last translation attempt produced no Chinese text.
LAST_TRANSLATION_ERROR = ""
LOCK_WAIT = 20.0

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
_EM_BASE = "https://np-listapi.eastmoney.com/comm/web/"
_AA_BASE = "https://wdata.aastocks.com/datafeed/getaafnnews.ashx?platform=website&showprotocol=0&newsrev=1"
_AA_LINK = "https://www.aastocks.com/en/stocks/news/aafn-con/{id}/top-news/{src}"

# (name, language, market hint, parser key, url)
AA_TYPES = (("71", "top-news"), ("91", "popular-news"),
            ("800003", "latest-news"), ("102", "research-report"))
EM_COLUMNS = (("350", "cn"), ("347", "cn"), ("351", "us"),
              ("354", "cn"), ("356", "us"))


def sources() -> List[Dict[str, Any]]:
    """Build the source list; req_trace / max are stable per call."""
    trace = str(int(time.time() * 1000))
    out: List[Dict[str, Any]] = []
    for ty, slug in AA_TYPES:
        out.append({
            "name": "AASTOCKS",
            "lang": "en",
            "hint": "hk",
            "parser": "aastocks",
            "url": f"{_AA_BASE}&lang=en&max=12&type={ty}",
        })
    for col, hint in EM_COLUMNS:
        out.append({
            "name": "東方財富",
            "lang": "zh",
            "hint": hint,
            "parser": "em_columns",
            "url": (f"{_EM_BASE}getNewsByColumns?client=web&biz=web_news_col"
                    f"&column={col}&order=1&needjump=false&pageindex=1&pagesize=15&req_trace={trace}"),
        })
    out.append({
        "name": "東方財富 7x24",
        "lang": "zh",
        "hint": "cn",
        "parser": "em_fast",
        "url": (f"{_EM_BASE}getFastNewsList?client=web&biz=web_724"
                f"&fastColumn=102&sortEnd=&pageSize=20&req_trace={trace}"),
    })
    return out


# ---------------------------------------------------------------------------
# Fetch + parse
# ---------------------------------------------------------------------------

def _get_json(url: str, timeout: float = FETCH_TIMEOUT) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={
        "User-Agent": _UA,
        "Referer": "https://www.eastmoney.com/" if "eastmoney" in url else "https://www.aastocks.com/",
        "Accept": "application/json, text/plain, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _clean(text: Any) -> str:
    return html.unescape(re.sub(r"\s+", " ", str(text or ""))).strip()


def parse_aastocks(data: Dict[str, Any], src: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = data.get("Data") or []
    out = []
    for r in rows:
        title = _clean(r.get("Title"))
        nid, nsrc = _clean(r.get("NewsID")), _clean(r.get("NewsSource"))
        if not title or not nid:
            continue
        out.append({
            "id": f"aa-{nid}",
            "title": title,
            "title_zh": None,
            "url": _AA_LINK.format(id=nid, src=nsrc or "AAFN"),
            "source": "AASTOCKS",
            "time": _clean(r.get("NewsTime"))[:19],
            "lang": "en",
            "hint": "hk",
            "summary": "",
        })
    return out


def parse_em_columns(data: Dict[str, Any], src: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = ((data.get("data") or {}).get("list")) or []
    out = []
    for r in rows:
        title = _clean(r.get("title"))
        code = _clean(r.get("code"))
        if not title:
            continue
        url = _clean(r.get("uniqueUrl") or r.get("url"))
        out.append({
            "id": f"em-{code or title[:24]}",
            "title": title,
            "title_zh": None,
            "url": url,
            "source": _clean(r.get("mediaName")) or "東方財富",
            "time": _clean(r.get("showTime"))[:19],
            "lang": "zh",
            "hint": src.get("hint", "cn"),
            "summary": _clean(r.get("summary"))[:220],
        })
    return out


def parse_em_fast(data: Dict[str, Any], src: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = ((data.get("data") or {}).get("fastNewsList")) or []
    out = []
    for r in rows:
        title = _clean(r.get("title"))
        code = _clean(r.get("code"))
        if not title:
            continue
        out.append({
            "id": f"emf-{code or title[:24]}",
            "title": title,
            "title_zh": None,
            "url": f"https://finance.eastmoney.com/a/{code}.html" if code else "",
            "source": "東方財富 7x24",
            "time": _clean(r.get("showTime"))[:19],
            "lang": "zh",
            "hint": "cn",
            "summary": _clean(r.get("summary"))[:220],
        })
    return out


_PARSERS = {
    "aastocks": parse_aastocks,
    "em_columns": parse_em_columns,
    "em_fast": parse_em_fast,
}


def fetch_sources(srcs: Optional[Sequence[Dict[str, Any]]] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Fetch all sources concurrently; never let one bad source break the feed."""
    srcs = list(srcs if srcs is not None else sources())
    items: List[Dict[str, Any]] = []
    errors: List[str] = []

    def one(src: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]], str]:
        try:
            data = _get_json(src["url"])
            return src["name"], _PARSERS[src["parser"]](data, src), ""
        except Exception as exc:  # noqa: BLE001 - source isolation is the point
            return src["name"], [], f"{src['name']}: {type(exc).__name__}"

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(one, s) for s in srcs]
        for f in as_completed(futs):
            try:
                name, parsed, err = f.result()
            except Exception as exc:  # pragma: no cover - defensive
                errors.append(f"worker: {type(exc).__name__}")
                continue
            if err:
                errors.append(err)
            items.extend(parsed)
    return items, errors


# ---------------------------------------------------------------------------
# Classify / dedupe / select
# ---------------------------------------------------------------------------

_HK = ("港股", "恒指", "恆指", "恆生", "港交所", "hkex", "hsi", "hst", "hong kong",
       "hkd", "港元", "匯豐", "騰訊", "tencent", "baba", "阿里巴巴", "美團",
       "hang seng", "h-share", "h shrs", "<hk ", "<h shrs", "aastocks",
       "港股通", "南向", "港元", "港府", "金管局", "hkma", "ipo", "新股")
_CN = ("a股", "滬", "深", "上證", "深證", "創業板", "人民幣", "rmb", "央行", "人行",
       "國務院", "工信部", "pmi", "內地", "mainland", "china", "chinese", "cn ",
       "<cn ", "cny", "滬深", "北向", "科創", "國企", "中證", "財新", "官方製造業",
       "A股", "上证", "人民币", "国务院", "内地", "制造业", "财政部", "发改委")
_US = ("美股", "納指", "納斯達克", "道指", "標普", "美聯儲", "聯儲局", "nasdaq",
       "s&p", "dow ", "wall street", "u.s.", "us ", "trump", "apple", "nvidia",
       "tesla", "microsoft", "google", "amazon", "meta ", "powell", "treasury yield",
       "非農", "jobs report", "sec ", "fed ", "白宮", "華爾街", "納斯達", "联储",
       "cpi", "pce", "矽谷", "美元", "美債", "美媒")


def classify(title: str, hint: str = "") -> str:
    """Score keywords and return 'hk' / 'cn' / 'us'; ties favour the hint."""
    low = " " + title.lower() + " "
    scores = {
        "hk": sum(1 for k in _HK if k.lower() in low),
        "cn": sum(1 for k in _CN if k.lower() in low),
        "us": sum(1 for k in _US if k.lower() in low),
    }
    best = max(scores.values())
    if best == 0:
        return hint if hint in ("hk", "cn", "us") else "cn"
    for key in (hint, "hk", "cn", "us"):
        if key in scores and scores[key] == best:
            return key
    return "cn"


def dedupe(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Drop repeated headlines (feeds overlap heavily) and identical ids."""
    seen_id, seen_title, out = set(), set(), []
    for it in items:
        key_id = it.get("id") or ""
        key_title = re.sub(r"[^\w\u4e00-\u9fff]+", "", it.get("title", "").lower())
        if not key_title or len(key_title) < 6:
            continue
        if key_id in seen_id or key_title in seen_title:
            continue
        seen_id.add(key_id)
        seen_title.add(key_title)
        out.append(dict(it))
    return out


QUOTA = {"hk": 8, "cn": 7, "us": 5}


def select_top20(items: Sequence[Dict[str, Any]], limit: int = NEWS_LIMIT) -> List[Dict[str, Any]]:
    """Per-market quota, newest first inside each bucket, then fill by time."""
    buckets: Dict[str, List[Dict[str, Any]]] = {"hk": [], "cn": [], "us": []}
    for it in items:
        it = dict(it)
        it["market"] = classify(it.get("title", ""), it.get("hint", ""))
        buckets[it["market"]].append(it)
    for v in buckets.values():
        v.sort(key=lambda x: x.get("time", ""), reverse=True)

    chosen: List[Dict[str, Any]] = []
    for market, quota in QUOTA.items():
        chosen.extend(buckets[market][:quota])
    if len(chosen) < limit:
        have = {x["id"] for x in chosen}
        rest = [x for x in items if x.get("id") not in have]
        rest.sort(key=lambda x: x.get("time", ""), reverse=True)
        chosen.extend(rest[:limit - len(chosen)])
    chosen.sort(key=lambda x: x.get("time", ""), reverse=True)
    return chosen[:limit]


# ---------------------------------------------------------------------------
# Translation (English headline -> Traditional Chinese)
# ---------------------------------------------------------------------------

def translate_enabled() -> bool:
    if os.environ.get("HSI_NEWS_TRANSLATE", "1").lower() in ("0", "false", "no", "off"):
        return False
    try:
        from . import config
        return bool(config.deepseek_api_key())
    except Exception:
        return bool(os.environ.get("DEEPSEEK_API_KEY"))


def _llm_config() -> Tuple[str, str, str]:
    try:
        from . import config
        return config.deepseek_api_key(), config.deepseek_base_url(), config.deepseek_model()
    except Exception:
        return (os.environ.get("DEEPSEEK_API_KEY", ""),
                os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash"))


def _translate_batch(batch: Sequence[Dict[str, Any]], key: str,
                     base: str, model: str) -> Optional[List[str]]:
    """Translate one small batch; return exactly len(batch) strings or None."""
    numbered = "\n".join(f"{i + 1}. {x['title']}" for i, x in enumerate(batch))
    prompt = (
        "You are a financial-news translator. Translate each English headline "
        "below into Traditional Chinese in Hong Kong financial style. Keep "
        "company names, tickers, percentages and numbers accurate; do not add "
        "commentary. Return ONLY a JSON array of strings with exactly "
        f"{len(batch)} items in the same order, no markdown fences.\n\n" + numbered
    )
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 2000,
        "stream": False,
    }
    # deepseek-v4-flash is a reasoner by default and can burn the whole token
    # budget on reasoning_content, leaving `content` empty (finish_reason
    # "length").  Same non-thinking switch the AI insight uses.
    ml = model.lower()
    if "reasoner" in ml:
        payload["thinking"] = {"type": "enabled"}
    elif any(tag in ml for tag in ("flash", "v4", "deepseek-chat")):
        payload["thinking"] = {"type": "disabled"}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{base.rstrip('/')}/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(req, timeout=LLM_TIMEOUT) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    text = str(((payload.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start = text.find("[")
    arr = json.loads(text[start:text.rfind("]") + 1]) if start >= 0 else []
    if not isinstance(arr, list) or len(arr) != len(batch):
        return None
    return [_clean(x) for x in arr]


def translate_titles(items: Sequence[Dict[str, Any]]) -> int:
    """Translate English headlines in small batches; mutate title_zh in place.

    Returns the number translated.  Any failure leaves title_zh as None so the
    UI can honestly show the original English instead of a fake translation.
    Batches are independent: one timeout never discards the other translations.
    """
    global LAST_TRANSLATION_ERROR
    LAST_TRANSLATION_ERROR = ""
    todo = [x for x in items if x.get("lang") == "en" and not x.get("title_zh")]
    if not todo:
        return 0
    if not translate_enabled():
        LAST_TRANSLATION_ERROR = "translation disabled / no LLM key"
        return 0
    key, base, model = _llm_config()
    if not key:
        LAST_TRANSLATION_ERROR = "no LLM key"
        return 0

    total = 0
    for i in range(0, len(todo), TRANSLATE_BATCH):
        batch = todo[i:i + TRANSLATE_BATCH]
        arr: Optional[List[str]] = None
        for _attempt in range(2):
            try:
                arr = _translate_batch(batch, key, base, model)
                if arr:
                    break
                LAST_TRANSLATION_ERROR = "unexpected translation count"
            except Exception as exc:  # noqa: BLE001 - best effort
                LAST_TRANSLATION_ERROR = f"{type(exc).__name__}: {str(exc)[:120]}"
                arr = None
        if not arr:
            continue
        for it, zh in zip(batch, arr):
            if zh and zh != it["title"]:
                it["title_zh"] = zh
                total += 1
    return total


# ---------------------------------------------------------------------------
# Shared snapshot cache
# ---------------------------------------------------------------------------

def snapshot_path() -> Path:
    env = os.environ.get("HSI_NEWS_SNAPSHOT")
    if env:
        return Path(env)
    # Resolve from the package so the path is stable regardless of the
    # systemd unit's WorkingDirectory or the caller's cwd.
    return Path(__file__).resolve().parent.parent / "data" / "news_snapshot.json"


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    if fcntl is None:  # pragma: no cover - Windows
        yield
        return
    lp = Path(str(path) + ".lock")
    lp.parent.mkdir(parents=True, exist_ok=True)
    with open(lp, "a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _read_snapshot() -> Optional[Dict[str, Any]]:
    try:
        with open(snapshot_path(), "r", encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) and isinstance(d.get("items"), list) else None
    except Exception:
        return None


def _write_snapshot(data: Dict[str, Any]) -> None:
    p = snapshot_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(p) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, p)


def build_snapshot() -> Dict[str, Any]:
    raw, errors = fetch_sources()
    items = select_top20(dedupe(raw))
    translated = translate_titles(items)
    return {
        "ts": time.time(),
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
        "total_sources": len(sources()),
        "raw_count": len(raw),
        "translated": translated,
        "errors": errors[:10],
        "status": "ok" if items else ("partial" if errors else "empty"),
    }


def load_news(force: bool = False) -> Dict[str, Any]:
    """Return a fresh-enough shared snapshot, refreshing it under one lock."""
    snap = _read_snapshot()
    fresh = snap and (time.time() - float(snap.get("ts", 0)) < SNAPSHOT_TTL)
    if fresh and not force:
        return {**snap, "stale": False}
    with _file_lock(snapshot_path()):
        again = _read_snapshot()
        if again and not force and time.time() - float(again.get("ts", 0)) < SNAPSHOT_TTL:
            return {**again, "stale": False}
        try:
            built = build_snapshot()
            if built["items"]:
                _write_snapshot(built)
                return {**built, "stale": False}
        except Exception as exc:  # noqa: BLE001
            errors = list((again or {}).get("errors", [])) + [f"refresh: {type(exc).__name__}"]
            if again:
                return {**again, "stale": True, "errors": errors}
            return {"ts": time.time(), "fetched_at": "", "items": [], "errors": errors,
                    "status": "error", "stale": True, "translated": 0, "raw_count": 0}
        if again:
            return {**again, "stale": True}
    return {"ts": time.time(), "fetched_at": "", "items": [], "errors": [],
            "status": "empty", "stale": False, "translated": 0, "raw_count": 0}
