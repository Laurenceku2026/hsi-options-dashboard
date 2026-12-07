"""Streamlit AppTest smoke test in mock mode (no OpenD / no network).

Run from anywhere:
    .venv/Scripts/python.exe scripts/test_app_ui.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"
# Keep auth state out of the real project data directory during tests.
os.environ["HSI_AUTH_SECRET"] = "app-ui-test-secret"
os.environ["HSI_USERS_PATH"] = str(
    Path(tempfile.mkdtemp(prefix="hsi-ui-auth-")) / "users.json"
)

from streamlit.testing.v1 import AppTest  # noqa: E402


def _authenticated_app() -> AppTest:
    """Run the app with an injected session (the login gate uses st.stop())."""
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90)
    at.session_state["auth_user"] = "test_admin"
    at.session_state["auth_role"] = "admin"
    at.session_state["auth_cookie_written"] = True
    return at.run()


def test_login_gate_blocks_dashboard() -> None:
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    # Unauthenticated visitors see ONLY the login portal, no dashboard widgets.
    assert len(at.tabs) == 0, len(at.tabs)
    assert len(at.get("plotly_chart")) == 0, "charts leaked past the login gate"
    assert len(at.dataframe) == 0, "tables leaked past the login gate"
    labels = [str(b.label) for b in at.get("button")]
    assert any("登入" in s or "Sign in" in s for s in labels), labels
    assert "⚙️" not in labels, "admin gear must not show before sign-in"
    assert len(at.get("text_input")) >= 2, "username/password fields missing"
    print("RESULT login gate: dashboard fully hidden")
    print("RESULT login buttons:", labels)


def _test_password() -> str:
    """Fake, test-only credential; a real admin password must never enter Git."""
    return "unit-test-only-pass-2026"


def test_login_flow() -> None:
    """Real sign-in: type credentials, submit, and reach the dashboard."""
    from hsi_dashboard.auth import create_user

    user, pw = "test_admin", _test_password()
    create_user(user, pw, "admin")
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
    assert len(at.tabs) == 0
    for ti in at.get("text_input"):
        if "帳號" in str(ti.label) or "Username" in str(ti.label):
            ti.set_value(user)
        else:
            ti.set_value(pw)
    at.run()
    for b in at.get("button"):
        if "登入" in str(b.label) or "Sign in" in str(b.label):
            b.click()
            break
    at.run()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert len(at.tabs) == 3, "dashboard did not unlock after valid sign-in"
    assert at.session_state.get("auth_user") == user
    assert len([b for b in at.get("button") if str(b.label) == "⚙️"]) == 1
    print("RESULT login flow: valid credentials unlock dashboard")

    # Wrong password stays on the login portal.
    bad = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
    for ti in bad.get("text_input"):
        if "帳號" in str(ti.label) or "Username" in str(ti.label):
            ti.set_value(user)
        else:
            ti.set_value("definitely-wrong")
    bad.run()
    for b in bad.get("button"):
        if "登入" in str(b.label) or "Sign in" in str(b.label):
            b.click()
            break
    bad.run()
    assert len(bad.tabs) == 0, "wrong password must not unlock the dashboard"
    assert not bad.session_state.get("auth_user")
    print("RESULT login flow: wrong password rejected")


def main() -> None:
    test_login_gate_blocks_dashboard()
    test_login_flow()
    at = _authenticated_app()
    errors = [e.value for e in at.exception]
    assert not errors, errors
    assert len(at.tabs) == 3, len(at.tabs)
    assert len(at.radio) == 1
    assert len(at.get("plotly_chart")) == 10
    assert len(at.dataframe) == 13
    assert len(at.get("download_button")) == 1
    all_exp = [str(e.label) for e in at.get("expander")]
    ai = [
        s
        for s in all_exp
        if "全局綜合智能解讀" in s or "Global AI read" in s
    ]
    # ONE global read, NOT one per board tab.
    assert len(ai) == 1, ai
    # Contract-level A/B/X keep neutral, software-only labels.
    abx = [s for s in all_exp if "A/B/X" in s]
    assert abx, "contract-level A/B/X expander missing"
    assert all("朋友" not in s and "friend" not in s.lower() for s in abx), abx
    # The global read is the last interactive block on the page.
    ai_pos = [
        i for i, s in enumerate(all_exp)
        if "全局綜合智能解讀" in s or "Global AI read" in s
    ]
    abx_pos = [i for i, s in enumerate(all_exp) if "A/B/X" in s]
    heat_pos = [
        i for i, s in enumerate(all_exp)
        if "熱力圖" in s or "heatmap" in s.lower()
    ]
    cross_pos = [
        i for i, s in enumerate(all_exp)
        if "宮位" in s or "Palace x data" in s
    ]
    assert len(heat_pos) == 3, heat_pos
    assert len(cross_pos) == 1, cross_pos
    assert min(ai_pos) > max(abx_pos + heat_pos + cross_pos), (
        ai_pos, abx_pos, heat_pos, cross_pos
    )
    # Dual-name labels: new name first, original palace name in parentheses.
    palace_frames = [
        d.value for d in at.dataframe
        if any("宮位" in str(c) or "Palace" in str(c) for c in d.value.columns)
    ]
    assert palace_frames, "crosscheck dataframe missing"
    cross_df = palace_frames[0]
    first_col = cross_df.iloc[:, 0].astype(str).tolist()
    assert any("資金流" in s and "財帛" in s for s in first_col), first_col
    assert any("就緒" in str(c) for c in cross_df.columns), list(cross_df.columns)
    assert any("缺數據原因" in str(c) for c in cross_df.columns), list(cross_df.columns)
    md = [str(m.value) for m in at.get("markdown")]
    assert any("本節就緒度" in s for s in md), "readiness title missing"
    assert any("缺數據清單" in s for s in md), "missing-data title missing"
    # Sidebar r: one slider plus a live tick-coverage caption and legacy note.
    sliders = at.get("slider")
    assert len(sliders) == 1, len(sliders)
    assert "主動買佔比 r" in str(sliders[0].label), sliders[0].label
    caps = [str(c.value) for c in at.get("caption")]
    assert any(
        "尚未載入數據" in s or "逐筆覆蓋" in s or "無可用逐筆" in s for s in caps
    ), "r coverage state caption missing"
    assert any("舊算法" in s for s in caps), "legacy r note missing"
    # Top-right gear appears only after sign-in and opens the admin dialog.
    gear_buttons = [b for b in at.get("button") if str(b.label) == "⚙️"]
    assert len(gear_buttons) == 1, len(gear_buttons)
    print("RESULT exceptions: 0")
    print("RESULT tabs:", len(at.tabs), "radio:", len(at.radio))
    print("RESULT plotly:", len(at.get("plotly_chart")), "dataframes:", len(at.dataframe))
    print("RESULT AI expanders:", len(ai), "position:", ai_pos, "ABX positions:", abx_pos)
    print("RESULT A/B/X expanders:", len(abx), abx[0])
    print("RESULT heatmap expanders:", len(heat_pos), heat_pos)
    print("RESULT crosscheck expanders:", len(cross_pos), cross_pos)
    print("RESULT crosscheck columns:", list(cross_df.columns))
    print("RESULT r slider:", len(sliders), "disabled:", getattr(sliders[0], "disabled", None))
    print("RESULT download buttons:", len(at.get("download_button")))
    print("APP UI TESTS PASSED")


if __name__ == "__main__":
    main()
