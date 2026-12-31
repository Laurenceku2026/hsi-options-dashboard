"""The simulator section is member-only; guests see a sign-in gate."""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"

from streamlit.testing.v1 import AppTest  # noqa: E402

EMAIL = "member@example.com"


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


def _text(at) -> str:
    parts = [str(x.value) for x in at.get("markdown")]
    parts += [str(x.value) for x in at.get("caption")]
    parts += [str(x.value) for x in at.get("info")]
    return "\n".join(parts)


def _member_sim() -> AppTest:
    at = _app("sim")
    at.session_state["acct_email"] = EMAIL
    at.run()
    return at


def test_guest_sees_gate() -> None:
    at = _app("sim")
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert at.session_state.get("top_nav") == "sim"
    nav = [str(b.label) for b in at.get("button")
           if str(getattr(b, "key", "")).startswith("nav_")]
    assert nav == ["即時看板", "回測", "實時模擬盤", "20大財經新聞"], nav
    assert len(at.tabs) == 0, "simulator section replaces the board tabs"
    body = _text(at)
    assert "僅供註冊用戶使用" in body, body[:500]
    assert "已登入" not in body
    buttons = [str(b.label) for b in at.get("button")]
    assert any("登入 / 註冊" in s for s in buttons), buttons
    print("  PASS guest: simulator button leads to member gate with sign-in")


def test_member_sees_workspace() -> None:
    at = _member_sim()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    body = _text(at)
    assert "僅供註冊用戶使用" not in body, body[:500]
    assert EMAIL in body, body[:500]
    assert "歷史期權鏈數據" in body
    assert "選擇回測時段" in body
    print("  PASS member: coverage + backtest window visible, no gate")


def test_window_preset_keeps_simulator_open() -> None:
    """Regression: picking a 6-month range must not bounce back to the board."""
    at = _member_sim()
    radio = next(r for r in at.get("radio") if "近 6 個月" in list(r.options))
    radio.set_value("近 6 個月").run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert at.session_state.get("top_nav") == "sim", at.session_state.get("top_nav")
    body = _text(at)
    assert "選擇回測時段" in body, body[:500]
    assert "規則編輯器" in body, body[:500]
    buttons = [str(b.label) for b in at.get("button")]
    assert "執行回測" in buttons, buttons
    assert "下載 Excel" not in buttons, "live board leaked back into view"
    print("  PASS 6-month preset stays on the simulator section")


def test_member_can_run_backtest() -> None:
    at = _member_sim()
    body = _text(at)
    assert "規則編輯器" in body, body[:500]
    assert "執行回測" in [str(b.label) for b in at.get("button")]
    # A short window keeps the event replay fast inside AppTest.
    for r in at.get("radio"):
        if "近 3 個月" in list(r.options):
            r.set_value("近 3 個月").run()
            break
    run_btn = next(b for b in at.get("button") if str(b.label) == "執行回測")
    run_btn.click().run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    body = _text(at)
    assert "回測結果" in body, body[-800:]
    assert "假設與限制" in body
    print("  PASS member: rule editor + event-replay backtest report render")


def test_paper_section_is_separate_and_member_only() -> None:
    at = _app("paper")
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert at.session_state.get("top_nav") == "paper"
    body = _text(at)
    assert "實時模擬盤" in body, body[:500]
    assert "僅供註冊用戶使用" in body, body[:500]
    assert "下載 Excel" not in [str(b.label) for b in at.get("button")]
    assert "執行回測" not in [str(b.label) for b in at.get("button")]
    print("  PASS guest: paper section is separate, member-gated, no board/backtest controls")


def test_member_backtest_has_no_quota_copy() -> None:
    """Quota is still charged, but no credit reminders are printed on the page."""
    at = _member_sim()
    body = _text(at)
    for phrase in ("剩餘可用次數", "執行回測將扣 1 次使用額度", "專業版：回測次數不限", "可用次數已用完"):
        assert phrase not in body, (phrase, body[-800:])
    assert "執行回測" in [str(b.label) for b in at.get("button")]
    print("  PASS member: backtest runs without quota reminder copy")


def test_gate_helper() -> None:
    from hsi_dashboard import simulator_ui
    import streamlit as st
    st.session_state.clear()
    assert not simulator_ui.is_member()
    st.session_state["acct_email"] = EMAIL
    assert simulator_ui.is_member()
    st.session_state.clear()
    print("  PASS membership check follows account identity")


def main() -> None:
    test_guest_sees_gate()
    test_member_sees_workspace()
    test_window_preset_keeps_simulator_open()
    test_paper_section_is_separate_and_member_only()
    test_member_backtest_has_no_quota_copy()
    test_member_can_run_backtest()
    test_gate_helper()
    print("SIMULATOR GATE TESTS PASSED")


if __name__ == "__main__":
    main()
