"""AppTest: the fourth nav section renders the public top-20 news feed."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
_TMP = tempfile.TemporaryDirectory(prefix="hsi-news-ui-")
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")
os.environ["HSI_DB_PATH"] = str(Path(_TMP.name) / "billing.sqlite3")
os.environ["HSI_NEWS_SNAPSHOT"] = str(Path(_TMP.name) / "news.json")
os.environ["HSI_NEWS_TRANSLATE"] = "0"
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"

from streamlit.testing.v1 import AppTest  # noqa: E402

ITEMS = [
    {"id": "aa-1", "title": "<H Shrs>HSI Turns North by 49 Pts; TENCENT Slump",
     "title_zh": "恆指升49點；騰訊受壓", "market": "hk", "lang": "en",
     "time": "2026-12-31 12:49:23", "source": "AASTOCKS", "summary": "",
     "url": "https://www.aastocks.com/en/stocks/news/aafn-con/NOW.1/top-news/AAFN"},
    {"id": "em-1", "title": "统计局：12月官方制造业PMI为49.5%",
     "title_zh": None, "market": "cn", "lang": "zh",
     "time": "2026-12-31 11:00:00", "source": "東方財富", "summary": "PMI 回升",
     "url": "https://finance.eastmoney.com/a/1.html"},
    {"id": "aa-2", "title": "Nasdaq Falls as Fed's Powell Signals Slower Cuts",
     "title_zh": None, "market": "us", "lang": "en",
     "time": "2026-12-31 10:30:00", "source": "AASTOCKS", "summary": "", "url": ""},
    {"id": "em-2", "title": "美股三大指數收低，科技股領跌",
     "title_zh": None, "market": "us", "lang": "zh",
     "time": "2026-12-31 09:00:00", "source": "東方財富", "summary": "", "url": ""},
]
Path(os.environ["HSI_NEWS_SNAPSHOT"]).write_text(json.dumps({
    "ts": time.time(), "fetched_at": "2026-12-31 12:50:00", "items": ITEMS,
    "status": "ok", "errors": [], "translated": 1, "raw_count": 40,
    "total_sources": 10,
}, ensure_ascii=False), encoding="utf-8")


def _click_nav(at: AppTest, key: str) -> None:
    btn = next(b for b in at.get("button") if getattr(b, "key", "") == key)
    btn.click().run()


def _text(at: AppTest) -> str:
    parts = [str(x.value) for x in at.get("markdown")]
    parts += [str(x.value) for x in at.get("caption")]
    return "\n".join(parts)


def test_news_tab_public_and_translated() -> None:
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
    _click_nav(at, "nav_news")
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert at.session_state["top_nav"] == "news"
    body = _text(at)
    assert "20大財經新聞" in body, body[:900]
    assert "更新時間：2026-12-31 12:50:00" in body, body[:900]
    assert "恆指升49點；騰訊受壓" in body, body[:900]
    assert "HSI Turns North" in body, "English original must stay visible"
    assert "開啟原文" in body and "AASTOCKS" in body
    assert "其中 1 則英文標題" in body, "untranslated headline must be reported"
    for tag in ("香港", "大陸", "美股"):
        assert tag in body, tag
    assert "不構成投資建議" in body
    # No login/Pro gate on this public section.
    assert "訪客請先登入或註冊" not in body
    radios = at.get("radio")
    assert radios and len(radios[0].options) == 4, radios
    assert "更新新聞" in [str(b.label) for b in at.get("button")]
    print("  PASS news tab: 4th nav, 20-feed copy, EN->ZH + honest fallback, no gate")


def test_news_market_filter() -> None:
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
    _click_nav(at, "nav_news")
    r = at.get("radio")[0]
    r.set_value("美股").run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    body = _text(at)
    assert "Nasdaq Falls" in body and "美股三大指數收低" in body
    assert "恆指升49點" not in body, "filter must hide other markets"
    assert "顯示 2 則（共 4 則）" in body, body[:600]
    print("  PASS market filter narrows the list without refetching")


def main() -> None:
    test_news_tab_public_and_translated()
    test_news_market_filter()
    print("NEWS UI TESTS PASSED")


if __name__ == "__main__":
    main()
