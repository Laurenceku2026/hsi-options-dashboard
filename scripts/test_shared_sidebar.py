"""The sidebar must be identical on all three sections."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
_TMP = tempfile.TemporaryDirectory(prefix="hsi-sidebar-")
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")
os.environ["HSI_DB_PATH"] = str(Path(_TMP.name) / "billing.sqlite3")
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"

from streamlit.testing.v1 import AppTest  # noqa: E402


def _click_nav(at: AppTest, key: str) -> None:
    btn = next(b for b in at.get("button") if getattr(b, "key", "") == key)
    btn.click().run()


def _app(nav: str = "live") -> AppTest:
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
    if nav == "sim":
        _click_nav(at, "nav_sim")
    elif nav == "paper":
        _click_nav(at, "nav_paper")
    return at


def _sidebar_signature(at: AppTest) -> tuple:
    sb = at.sidebar
    return (
        tuple((s.key, str(s.label)) for s in sb.get("slider")),
        tuple(str(s.label) for s in sb.get("text_input")),
        tuple(str(s.label) for s in sb.get("number_input")),
        tuple(str(e.label) for e in sb.get("expander")),
        len(sb.get("caption")),
        len(sb.get("markdown")),
    )


def test_sidebar_identical_on_all_sections() -> None:
    sigs = {}
    for nav in ("live", "sim", "paper"):
        at = _app(nav)
        assert not [e.value for e in at.exception], [e.value for e in at.exception]
        sigs[nav] = _sidebar_signature(at)
        # Core sidebar controls must exist on every section.
        assert any(k == "buy_ratio_slider" for k, _ in sigs[nav][0]), nav
        assert any("OpenD Host" in x for x in sigs[nav][1]), nav
        assert any("OpenD Port" in x for x in sigs[nav][2]), nav
        assert len(sigs[nav][3]) >= 2, (nav, sigs[nav][3])
    assert sigs["sim"] == sigs["live"], (sigs["live"], sigs["sim"])
    assert sigs["paper"] == sigs["live"], (sigs["live"], sigs["paper"])
    print("  PASS live / backtest / paper share one identical sidebar")


def test_switching_sections_does_not_duplicate_sidebar() -> None:
    at = _app("paper").run()
    sig = _sidebar_signature(at)
    assert len([s for s in at.sidebar.get("slider") if s.key == "buy_ratio_slider"]) == 1
    # Navigate back and forth: widget keys must stay unique (no double render).
    _click_nav(at, "nav_live")
    _click_nav(at, "nav_sim")
    assert _sidebar_signature(at) == sig
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    print("  PASS sidebar is rendered once and stable across navigation")


if __name__ == "__main__":
    test_sidebar_identical_on_all_sections()
    test_switching_sections_does_not_duplicate_sidebar()
    print("OK  shared sidebar")
