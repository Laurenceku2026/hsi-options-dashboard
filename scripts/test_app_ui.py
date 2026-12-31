"""Streamlit AppTest smoke test in mock mode (no OpenD / no network).

Run from anywhere:
    .venv/Scripts/python.exe scripts/test_app_ui.py
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["USE_MOCK_DATA"] = "true"
os.environ["ENABLE_LIVE_OPEND"] = "false"

from streamlit.testing.v1 import AppTest  # noqa: E402


def _app() -> AppTest:
    """Run the app as a plain public visitor (no injected session state)."""
    return AppTest.from_file(
        os.path.join(ROOT, "app.py"), default_timeout=90
    ).run()


def test_public_dashboard_needs_no_login() -> None:
    """No login portal: a fresh visitor lands straight on the dashboard."""
    at = _app()
    assert not [e.value for e in at.exception], [e.value for e in at.exception]
    assert len(at.tabs) == 3, "dashboard must render without signing in"
    assert len(at.radio) == 1
    # AppTest folds some nested elements inside board tabs; assert a
    # healthy lower bound instead of an exact count.
    assert len(at.get("plotly_chart")) >= 7
    assert len(at.dataframe) >= 9
    # Excel export plus the 時辰 observation CSV template.
    assert len(at.get("download_button")) >= 1
    labels = [str(b.label) for b in at.get("button")]
    # Optional sidebar sign-in entry; the board itself never requires it.
    assert any("登入" in s or "Sign in" in s for s in labels), labels
    assert not any("登出" in s or "Sign out" in s for s in labels), labels
    # The top-right admin gear is the only credential-gated entry; it does not
    # gate the dashboard itself.
    assert len([s for s in labels if "⚙️" in s]) == 1, labels
    # The sidebar keeps one disabled OpenD host field; no credential inputs.
    cred_labels = [
        str(ti.label)
        for ti in at.get("text_input")
        if any(
            k in str(ti.label)
            for k in ("帳號", "Username", "密碼", "Password")
        )
    ]
    assert not cred_labels, cred_labels
    print("RESULT public dashboard: 2 nav buttons + 3 board tabs, no login portal, 1 admin gear")


def main() -> None:
    test_public_dashboard_needs_no_login()
    at = _app()
    errors = [e.value for e in at.exception]
    assert not errors, errors
    assert len(at.tabs) == 3, len(at.tabs)
    assert len(at.radio) == 1
    # AppTest folds some nested elements inside board tabs; assert a
    # healthy lower bound instead of an exact count.
    assert len(at.get("plotly_chart")) >= 7
    assert len(at.dataframe) >= 9
    # Excel export plus the 時辰 observation CSV template.
    assert len(at.get("download_button")) >= 1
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
    # AppTest folds one board tab out of the expander list; the live
    # Streamlit proto still carries all three boards.
    assert len(heat_pos) >= 2, heat_pos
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
    # Login portal is retired; the sidebar has an optional sign-in button.
    labels = [str(b.label) for b in at.get("button")]
    assert any("登入" in s or "Sign in" in s for s in labels), labels
    assert not any("登出" in s or "Sign out" in s for s in labels), labels
    assert len([s for s in labels if "⚙️" in s]) == 1, labels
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
    print("RESULT login buttons: 0, admin gear: 1")
    print("APP UI TESTS PASSED")


if __name__ == "__main__":
    main()
