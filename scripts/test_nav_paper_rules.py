"""Nav prominence, ruleset inheritance and live-rule updates."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
_TMP = tempfile.TemporaryDirectory(prefix="hsi-nav-rules-")
os.environ["HSI_MARKET_DB_PATH"] = str(Path(_TMP.name) / "market.sqlite3")
os.environ["HSI_DB_PATH"] = str(Path(_TMP.name) / "billing.sqlite3")
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"

from streamlit.testing.v1 import AppTest  # noqa: E402
from hsi_dashboard import paper_engine, sim_rules, store  # noqa: E402

EMAIL = "member@example.com"
FREE_EMAIL = "free@example.com"
store.init_db()
store.create_user(EMAIL, "Passw0rd!")
store.create_user(FREE_EMAIL, "Passw0rd!")
store.set_pro(EMAIL)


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


def _text(at: AppTest) -> str:
    # Injected <style> blocks are markdown elements but not visible prose;
    # excluding them keeps text assertions stable when CSS grows.
    parts = [str(x.value) for x in at.get("markdown") if "<style>" not in str(x.value)]
    parts += [str(x.value) for x in at.get("caption")]
    return "\n".join(parts)


def _member(nav: str = "paper", email: str = EMAIL) -> AppTest:
    at = _app(nav)
    at.session_state["acct_email"] = email
    at.run()
    return at


def _setup_rulesets() -> None:
    base = sim_rules.normalize_rules(None)
    sim_rules.save_ruleset(EMAIL, "alpha", base)
    sim_rules.save_ruleset(EMAIL, "beta", base)


def test_nav_buttons_are_all_prominent() -> None:
    at = _app("live")
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    md = [str(x.value) for x in at.get("markdown")]
    css = [s for s in md if "hsi-nav-marker" in s and "<style>" in s]
    assert len(css) == 1, css
    assert "#1f6feb" in css[0], "blue accent for active/inactive states"
    markers = [s for s in md if 'class="hsi-nav-marker' in s]
    assert len(markers) == 4, markers
    assert sum("hsi-nav-active" in s for s in markers) == 1, markers
    labels = [str(b.label) for b in at.get("button")
              if str(getattr(b, "key", "")).startswith("nav_")]
    assert labels == ["即時看板", "回測", "實時模擬盤", "20大財經新聞"], labels
    assert "藍色實心" in _text(at)
    # No red primary button on the nav anymore (theme primaryColor is red).
    for b in at.get("button"):
        if str(getattr(b, "key", "")).startswith("nav_"):
            assert b.proto.type == "secondary", b.proto.type
    print("  PASS nav: four outlined blue buttons, one explicit active marker")


def test_paper_inherits_backtest_ruleset() -> None:
    _setup_rulesets()
    at = _member("sim")
    sel = next(s for s in at.get("selectbox") if getattr(s, "key", "") == "sim_active_name")
    sel.set_value("beta").run()
    assert at.session_state["sim_active_name"] == "beta"
    _click_nav(at, "nav_paper")
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert at.session_state["top_nav"] == "paper"
    sel2 = next(s for s in at.get("selectbox") if getattr(s, "key", "") == "sim_active_name")
    assert sel2.value == "beta", sel2.value
    body = _text(at)
    assert "實時模擬盤規則" in body and "沿用回測所選" in body, body[:1200]
    assert "規則編輯器" in body, body[:1200]
    assert "執行回測" not in [str(b.label) for b in at.get("button")]
    print("  PASS paper: inherits the backtest ruleset and shows the editable rules")


def test_paper_change_follows_back_to_backtest() -> None:
    at = _member("paper")
    sel = next(s for s in at.get("selectbox") if getattr(s, "key", "") == "sim_active_name")
    sel.set_value("alpha").run()
    _click_nav(at, "nav_sim")
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    sel2 = next(s for s in at.get("selectbox") if getattr(s, "key", "") == "sim_active_name")
    assert sel2.value == "alpha", sel2.value
    print("  PASS paper: ruleset selection is shared in both directions")


def test_paper_is_pro_only() -> None:
    at = _member("paper", FREE_EMAIL)
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    body = _text(at)
    assert "實時模擬盤為專業版功能" in body, body[:1200]
    assert "規則編輯器" not in body and "實時模擬盤規則" not in body, body[:1200]
    assert "啟用實時模擬盤" not in [str(b.label) for b in at.get("button")]
    assert "升級到專業版" in [str(b.label) for b in at.get("button")]
    # Pro account on the same page sees the full workspace.
    at2 = _member("paper", EMAIL)
    assert "實時模擬盤規則" in _text(at2), _text(at2)[:1200]
    print("  PASS paper: free accounts get the Pro gate, Pro accounts get the workspace")


def test_update_rules_keeps_session_history() -> None:
    rules = sim_rules.normalize_rules(None)
    sid = paper_engine.start(EMAIL, "alpha", rules)
    before = paper_engine.active_session(EMAIL)
    assert before and json.loads(before["payload"])["capital"] == int(rules["capital"])
    changed = {**rules, "capital": 777777}
    assert paper_engine.update_rules(EMAIL, changed, "alpha")
    after = paper_engine.active_session(EMAIL)
    assert json.loads(after["payload"])["capital"] == 777777
    assert after["cash"] == before["cash"] and after["equity"] == before["equity"]
    assert after["started_at"] == before["started_at"]
    assert any(e["kind"] == "rules" for e in paper_engine.events(sid))
    paper_engine.stop(EMAIL)
    assert not paper_engine.update_rules(EMAIL, rules, "alpha")
    print("  PASS engine: running rules can be updated without wiping the session")


def main() -> None:
    test_nav_buttons_are_all_prominent()
    test_paper_inherits_backtest_ruleset()
    test_paper_change_follows_back_to_backtest()
    test_paper_is_pro_only()
    test_update_rules_keeps_session_history()
    print("NAV / PAPER RULES TESTS PASSED")


if __name__ == "__main__":
    main()
