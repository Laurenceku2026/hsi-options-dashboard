"""Regression test: language switch takes effect on the same rerun.

Run from anywhere:
    .venv/Scripts/python.exe scripts/test_lang_switch.py

Before the fix, ``lang`` was only updated inside ``render_lang_select``, which
runs after ``st.title`` and the sidebar account header. Switching to English
therefore rendered Chinese (and vice versa) until the next interaction.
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

ZH_TITLE = "恆指期權月度策略看板"
EN_TITLE = "HSI Options Monthly Strategy Board"


def _state(at: AppTest):
    errs = [e.value for e in at.exception]
    assert not errs, errs
    title = str(at.get("title")[0].value)
    caps = [str(c.value) for c in at.get("caption")]
    lang = [s.value for s in at.get("selectbox") if s.key == "main_lang_select"]
    return title, caps, (lang[0] if lang else None)


def main() -> None:
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=90).run()
    title, caps, choice = _state(at)
    assert title == ZH_TITLE, title
    assert choice == "繁體中文", choice
    assert any("使用者: 訪客" in c for c in caps), caps[:5]
    print("RESULT initial: Chinese title + 使用者: 訪客")

    at.selectbox(key="main_lang_select").set_value("English").run()
    title, caps, choice = _state(at)
    assert title == EN_TITLE, title
    assert choice == "English", choice
    assert any("User: Guest" in c for c in caps), caps[:5]
    assert not any("使用者: 訪客" in c for c in caps), "Chinese sidebar leaked into EN"
    print("RESULT -> English: English title + User: Guest (same rerun)")

    at.selectbox(key="main_lang_select").set_value("繁體中文").run()
    title, caps, choice = _state(at)
    assert title == ZH_TITLE, title
    assert choice == "繁體中文", choice
    assert any("使用者: 訪客" in c for c in caps), caps[:5]
    print("RESULT -> Chinese: Chinese title + 使用者: 訪客 (same rerun)")
    print("LANG SWITCH TESTS PASSED")


if __name__ == "__main__":
    main()
