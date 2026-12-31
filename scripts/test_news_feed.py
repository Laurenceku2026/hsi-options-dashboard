"""Offline tests for the top-20 news feed: parsing, dedupe, market split,
translation fallback and the shared snapshot cache."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["HSI_NEWS_TRANSLATE"] = "0"

from hsi_dashboard import news_feed  # noqa: E402
from hsi_dashboard.i18n import _MESSAGES  # noqa: E402

AA_PAYLOAD = {"Code": 1, "Data": [
    {"NewsID": "NOW.1561709", "NewsTime": "2026-12-31 12:49:23",
     "Title": "<H Shrs>HSI Turns North by 49 Pts; TENCENT, BABA Slump 40%+",
     "NewsSource": "AAFN"},
    {"NewsID": "NOW.1561704", "NewsTime": "2026-12-31 12:30:25",
     "Title": "Apple Accepts Samsung's 30% Mobile DRAM Price Hike: Wire",
     "NewsSource": "AAFN"},
    {"NewsID": "", "NewsTime": "2026-12-31 12:00:00", "Title": "No id, skipped"},
]}
EM_COL_PAYLOAD = {"data": {"list": [
    {"code": "202612313969057694", "title": "茅台、五粮液等多家酒企召开经销商大会",
     "uniqueUrl": "https://finance.eastmoney.com/a/202612313969057694.html",
     "mediaName": "每日经济新闻", "showTime": "2026-12-31 12:57:11",
     "summary": "酒企渠道改革"},
    {"code": "202612313969057695", "title": "统计局：12月官方制造业PMI为49.5%",
     "uniqueUrl": "", "mediaName": "", "showTime": "2026-12-31 11:00:00"},
]}}
EM_FAST_PAYLOAD = {"data": {"fastNewsList": [
    {"code": "202612313969057886", "title": "现货白银日内大涨4%",
     "showTime": "2026-12-31 12:58:50", "summary": "白银"},
]}}


def test_parse_aastocks():
    src = {"name": "AASTOCKS", "hint": "hk", "lang": "en"}
    rows = news_feed.parse_aastocks(AA_PAYLOAD, src)
    assert len(rows) == 2, rows
    r = rows[0]
    assert r["lang"] == "en" and r["hint"] == "hk" and r["title_zh"] is None
    assert r["time"] == "2026-12-31 12:49:23"
    assert r["url"] == "https://www.aastocks.com/en/stocks/news/aafn-con/NOW.1561709/top-news/AAFN"
    assert "HSI Turns North" in r["title"]
    print("  PASS AAStocks English feed parsing + link construction")


def test_parse_eastmoney():
    col = news_feed.parse_em_columns(EM_COL_PAYLOAD, {"hint": "cn"})
    fast = news_feed.parse_em_fast(EM_FAST_PAYLOAD, {"hint": "cn"})
    assert len(col) == 2 and col[0]["source"] == "每日经济新闻"
    assert col[1]["source"] == "東方財富" and col[1]["url"] == ""
    assert len(fast) == 1 and fast[0]["url"].endswith("202612313969057886.html")
    assert all(x["lang"] == "zh" for x in col + fast)
    print("  PASS Eastmoney column / 7x24 parsing")


def test_dedupe_and_classify():
    items = news_feed.parse_aastocks(AA_PAYLOAD, {"hint": "hk"})
    items += news_feed.parse_em_columns(EM_COL_PAYLOAD, {"hint": "cn"})
    items.append(dict(items[0]))
    items.append({**items[1], "id": "other", "title": items[1]["title"] + " "})
    assert len(news_feed.dedupe(items)) == 4
    assert news_feed.classify("HSI Turns North; Hang Seng and HKD") == "hk"
    assert news_feed.classify("统计局：官方制造业PMI升至49.5%") == "cn"
    assert news_feed.classify("Nasdaq falls as Fed's Powell signals slower cuts") == "us"
    assert news_feed.classify("Random headline", "us") == "us"
    print("  PASS dedupe by id/title + HK/CN/US keyword classification")


def test_select_top20_quota():
    raw = []
    for i in range(30):
        for market, word in (("hk", "HSI Hang Seng 港股"), ("cn", "A股 制造业 PMI"),
                             ("us", "Nasdaq Fed 美股")):
            raw.append({"id": f"{market}-{i}", "title": f"{word} headline {i}",
                        "time": f"2026-12-31 12:{i:02d}:00", "hint": market})
    out = news_feed.select_top20(raw)
    assert len(out) == 20, len(out)
    counts = {m: sum(1 for x in out if x["market"] == m) for m in ("hk", "cn", "us")}
    assert counts == news_feed.QUOTA, counts
    times = [x["time"] for x in out]
    assert times == sorted(times, reverse=True), times
    print("  PASS top-20 keeps HK/CN/US quota and sorts newest first")


def test_translate_disabled_and_http_shape():
    items = news_feed.parse_aastocks(AA_PAYLOAD, {"hint": "hk"})
    assert news_feed.translate_titles(items) == 0
    assert all(x["title_zh"] is None for x in items)
    with mock.patch.dict(os.environ, {"HSI_NEWS_TRANSLATE": "1"}), \
         mock.patch.object(news_feed, "translate_enabled", return_value=True), \
         mock.patch.object(news_feed, "_llm_config", return_value=("k", "https://api.deepseek.com", "m")):
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps({"choices": [{"message": {"content":
                '["恆指升49點；騰訊、阿里巴巴今年跌逾四成", "蘋果接受三星記憶體加價三成"]'}}]}).encode()
        with mock.patch.object(news_feed.urllib.request, "urlopen", return_value=Resp()):
            assert news_feed.translate_titles(items) == 2
        assert items[0]["title_zh"].startswith("恆指")
        assert "HSI Turns North" in items[0]["title"]
    bad = news_feed.parse_aastocks(AA_PAYLOAD, {"hint": "hk"})
    with mock.patch.object(news_feed, "translate_enabled", return_value=True), \
         mock.patch.object(news_feed, "_llm_config", return_value=("k", "https://api.deepseek.com", "m")), \
         mock.patch.object(news_feed.urllib.request, "urlopen", side_effect=OSError("offline")):
        assert news_feed.translate_titles(bad) == 0
    assert all(x["title_zh"] is None for x in bad)
    print("  PASS batch translation + honest fallback when LLM fails")


def test_snapshot_cache_and_force():
    tmp = tempfile.TemporaryDirectory(prefix="hsi-news-test-")
    snap = Path(tmp.name) / "news.json"
    os.environ["HSI_NEWS_SNAPSHOT"] = str(snap)
    fake = {"ts": time.time(), "fetched_at": "2026-12-31 12:00:00",
            "items": [{"id": "x", "title": "cached", "market": "hk", "lang": "zh",
                       "time": "2026-12-31 12:00:00", "source": "T", "url": "",
                       "title_zh": None, "summary": ""}],
            "status": "ok", "errors": [], "translated": 0, "raw_count": 1}
    snap.write_text(json.dumps(fake), encoding="utf-8")
    with mock.patch.object(news_feed, "build_snapshot", return_value=fake) as build:
        got = news_feed.load_news()
        assert got["items"][0]["title"] == "cached" and not got["stale"]
        build.assert_not_called(), "TTL-fresh snapshot must not refetch"
        forced = news_feed.load_news(force=True)
        build.assert_called_once()
        assert not forced["stale"]
    os.environ.pop("HSI_NEWS_SNAPSHOT", None)
    tmp.cleanup()
    print("  PASS shared snapshot TTL + explicit refresh")


def test_i18n_keys():
    keys = ["tab_news", "news_title", "news_caption", "news_filter_all",
            "news_filter_hk", "news_filter_cn", "news_filter_us",
            "news_market_hk", "news_market_cn", "news_market_us",
            "news_refresh", "news_updated", "news_stale",
            "news_translate_unavailable", "news_empty", "news_open",
            "news_disclaimer", "news_source_status"]
    for lang in ("zh-Hant", "en"):
        missing = [k for k in keys if k not in _MESSAGES[lang]]
        assert not missing, (lang, missing)
    print("  PASS news i18n keys present in both languages")


def main():
    os.environ["HSI_NEWS_TRANSLATE"] = "0"
    for fn in (test_parse_aastocks, test_parse_eastmoney, test_dedupe_and_classify,
               test_select_top20_quota, test_translate_disabled_and_http_shape,
               test_snapshot_cache_and_force, test_i18n_keys):
        fn()
    print("NEWS FEED TESTS PASSED")


if __name__ == "__main__":
    main()
