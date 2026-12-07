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


def main() -> None:
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
    errors = [e.value for e in at.exception]
    assert not errors, errors
    assert len(at.tabs) == 3, len(at.tabs)
    assert len(at.radio) == 1
    assert len(at.get("plotly_chart")) == 10
    assert len(at.dataframe) == 12
    assert len(at.get("download_button")) == 1
    ai = [
        e.label
        for e in at.get("expander")
        if "全局綜合智能解讀" in str(e.label) or "Global AI read" in str(e.label)
    ]
    # ONE global read at the top, NOT one per board tab.
    assert len(ai) == 1, ai
    # Contract-level A/B/X keep neutral, software-only labels.
    abx = [str(e.label) for e in at.get("expander") if "A/B/X" in str(e.label)]
    assert abx, "contract-level A/B/X expander missing"
    assert all("朋友" not in s and "friend" not in s.lower() for s in abx), abx
    print("RESULT exceptions: 0")
    print("RESULT tabs:", len(at.tabs), "radio:", len(at.radio))
    print("RESULT plotly:", len(at.get("plotly_chart")), "dataframes:", len(at.dataframe))
    print("RESULT AI expanders:", len(ai))
    print("RESULT A/B/X expanders:", len(abx), abx[0])
    print("RESULT download buttons:", len(at.get("download_button")))
    print("APP UI TESTS PASSED")


if __name__ == "__main__":
    main()
