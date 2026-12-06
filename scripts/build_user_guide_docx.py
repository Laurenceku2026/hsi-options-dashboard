"""Generate Word doc from the user guide HTML (requires python-docx)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCX_PATH = ROOT / "docs" / "恆指期權月度策略看板-使用說明與分析框架.docx"
HTML_PATH = ROOT / "docs" / "恆指期權月度策略看板-使用說明與分析框架.html"


def strip_tags(html: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.I)
    text = re.sub(r"<li>", "• ", text, flags=re.I)
    text = re.sub(r"</li>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    text = re.sub(r"&amp;", "&", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def main() -> int:
    try:
        from docx import Document
        from docx.enum.text import WD_PARAGRAPH_ALIGNMENT
        from docx.shared import Pt
    except ImportError:
        print("Install: pip install python-docx")
        return 1

    if not HTML_PATH.is_file():
        print(f"Missing: {HTML_PATH}")
        return 1

    raw = HTML_PATH.read_text(encoding="utf-8")
    # Rough structure: split on h1/h2/h3
    parts = re.split(r"<h([123])[^>]*>(.*?)</h\1>", raw, flags=re.S | re.I)
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Microsoft JhengHei"
    style.font.size = Pt(11)

    title_done = False
    i = 0
    body_buf = parts[0]
    if "<h1" in body_buf:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", body_buf, re.S | re.I)
        if m:
            p = doc.add_heading(strip_tags(m.group(1)), level=0)
            p.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            title_done = True

    idx = 1
    while idx < len(parts):
        level = parts[idx]
        heading = strip_tags(parts[idx + 1])
        content = parts[idx + 2] if idx + 2 < len(parts) else ""
        idx += 3
        lvl = int(level)
        doc.add_heading(heading, level=min(lvl, 3))
        for block in re.split(r"</?(?:p|motion-div|div|note)[^>]*>", content, flags=re.I):
            block = strip_tags(block)
            if not block or block.startswith("提示："):
                continue
            for para in block.split("\n\n"):
                para = para.strip()
                if para:
                    doc.add_paragraph(para)

    if not title_done:
        doc.add_heading("恆指期權月度策略看板：使用說明與分析框架", level=0)

    DOCX_PATH.parent.mkdir(parents=True, exist_ok=True)
    doc.save(DOCX_PATH)
    print(f"Wrote: {DOCX_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())