"""The simulator tab is the first member-only feature; guests see a sign-in gate."""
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


def _app() -> AppTest:
    return AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()


def _text(at) -> str:
    parts = [str(x.value) for x in at.get("markdown")]
    parts += [str(x.value) for x in at.get("caption")]
    parts += [str(x.value) for x in at.get("info")]
    return "\n".join(parts)


def test_guest_sees_gate() -> None:
    at = _app()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    labels = [str(x.label) for x in at.tabs]
    assert len(labels) == 5, labels
    assert labels[0] == "即時看板", labels
    assert labels[-1] == "模擬盤與回測", labels
    body = _text(at)
    assert "僅供註冊用戶使用" in body, body[:500]
    assert "已登入" not in body
    buttons = [str(b.label) for b in at.get("button")]
    assert any("登入 / 註冊" in s for s in buttons), buttons
    print("  PASS guest: 2nd top-level tab is member-gated with a sign-in entry")


def test_member_sees_workspace() -> None:
    at = _app()
    at.session_state["acct_email"] = EMAIL
    at.run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    body = _text(at)
    assert "僅供註冊用戶使用" not in body, body[:500]
    assert EMAIL in body, body[:500]
    assert "歷史期權鏈數據" in body
    assert "選擇回測時段" in body
    print("  PASS member: coverage + backtest window visible, no gate")


def test_member_can_run_backtest() -> None:
    at = _app()
    at.session_state["acct_email"] = EMAIL
    at.run()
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
    test_member_can_run_backtest()
    test_gate_helper()
    print("SIMULATOR GATE TESTS PASSED")


if __name__ == "__main__":
    main()
