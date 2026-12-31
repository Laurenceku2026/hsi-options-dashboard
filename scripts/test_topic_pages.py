#!/usr/bin/env python3
"""Content-quality checks for the three bilingual topic directories.

Run: .venv/Scripts/python.exe scripts/test_topic_pages.py
Pure stdlib. Complements test_site_seo.py (SEO basics) and
test_topic_lang.js (language-switch runtime).
"""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS = ROOT / "site" / "apps"
CANON = "https://www.techlife-suite.com/"
SLUGS = ("dfss", "hsi-options", "life-tools")

passed = failed = 0


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print("FAIL: " + label)


class Structure(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.mismatch: list[tuple] = []
        self.data_en_tags: list[tuple[str, bool]] = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if "data-en" in d:
            self.data_en_tags.append((tag, False))
        if tag not in ("meta", "link", "br", "hr", "img", "input"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        else:
            self.mismatch.append((tag, list(self.stack[-3:])))


sitemap_urls = [
    e.text for e in ET.fromstring((APPS / "sitemap.xml").read_text(encoding="utf-8"))
    .findall("{http://www.sitemaps.org/schemas/sitemap/0.9}url/"
             "{http://www.sitemaps.org/schemas/sitemap/0.9}loc")
]
home = (APPS / "index.html").read_text(encoding="utf-8")

docs: dict[str, str] = {}
for slug in SLUGS:
    p = APPS / slug / "index.html"
    check(p.is_file(), slug + " has an index.html")
    if not p.is_file():
        continue
    s = p.read_text(encoding="utf-8")
    docs[slug] = s
    url = CANON + slug + "/"
    label = slug + " "

    check(url in sitemap_urls, label + "URL is in the sitemap")
    check('href="/' + slug + '/"' in home, label + "is linked from the homepage")

    # Self-contained: no external CSS/JS, no client-side redirect.
    check("<link rel=\"stylesheet\"" not in s and "<script src=" not in s,
          label + "has no external CSS/JS")
    check("http-equiv=\"refresh\"" not in s.lower() and "location.href" not in s,
          label + "has no client-side redirect")
    check("noindex" not in s.lower(), label + "is indexable")

    # Language switch: bootstrap + main script, shared storage key.
    check(len(re.findall(r"<script>", s)) == 2, label + "has exactly 2 inline scripts")
    check("tls-lang" in s and "navigator.languages" in s,
          label + "shares the site-wide language preference")
    head_title = re.search(r"document\.title = '(.*?)'", s)
    check(head_title is not None and head_title.group(1) != re.search(r"<title>(.*?)</title>", s).group(1),
          label + "bootstrap has a distinct English title")
    check("var TITLE = " in s and "var DESC = " in s,
          label + "main script has page-specific title/description")

    # data-en must sit on leaf text elements: apply() replaces textContent.
    st = Structure()
    st.feed(s)
    check(not st.stack and not st.mismatch, label + "HTML tags are balanced")
    check(set(t for t, _ in st.data_en_tags) <= {"a", "span", "p", "h1", "h2", "div"},
          label + "data-en sits on text elements only")
    leafs = list(re.finditer(
        r'<([a-zA-Z0-9]+)[^>]*\bdata-en="[^"]*"[^>]*>(.*?)</\1>', s, re.S))
    check(len(leafs) == len(st.data_en_tags), label + "every data-en element is closed")
    check(all("<" not in m.group(2) for m in leafs),
          label + "data-en elements contain text only (no child elements)")
    check(len(st.data_en_tags) >= 20, label + "is fully bilingual")

    # Structured data agrees with the visible catalogue.
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S).group(1))
    check(ld["@type"] == "CollectionPage", label + "JSON-LD is a CollectionPage")
    check(ld["url"] == url, label + "JSON-LD url matches canonical")
    check(ld["breadcrumb"]["itemListElement"][1]["item"] == url,
          label + "breadcrumb ends on this page")
    check(ld["mainEntity"]["numberOfItems"] == s.count('class="tool-name"'),
          label + "JSON-LD item count matches visible tools")
    check(len(ld["mainEntity"]["itemListElement"]) == s.count('class="tool-name"'),
          label + "JSON-LD lists every tool")
    check(s.count('class="method-kw"') >= 4, label + "has a substantive method index")
    check(s.count('class="tool-note"') == s.count('class="tool-name"'),
          label + "every tool has a description (not a bare link list)")
    check('id="tools"' in s and 'id="methods"' in s and 'id="more"' in s,
          label + "is a directory (tools, methods, cross links)")
    check(all(('href="/' + o + '/"') in s for o in SLUGS),
          label + "nav links all three directories")
    check(("href=\"" + CANON + "\"") in s or 'href="https://www.techlife-suite.com/"' in s,
          label + "links back to the homepage")

    # Each page owns a distinct keyword set and a unique title.
    kw = re.search(r'<meta name="keywords" content="(.*?)">', s, re.S)
    check(kw is not None, label + "declares page-specific keywords")
    if kw:
        check(kw.group(1) != re.search(r'<meta name="keywords" content="(.*?)">', home, re.S).group(1),
              label + "keywords differ from the homepage")

titles = [re.search(r"<title>(.*?)</title>", d, re.S).group(1) for d in docs.values()]
descs = [re.search(r'<meta name="description" content="(.*?)">', d, re.S).group(1)
         for d in docs.values()]
check(len(set(titles)) == len(SLUGS), "all three titles are unique")
check(len(set(descs)) == len(SLUGS), "all three descriptions are unique")
check(all(t not in home for t in titles), "topic titles are not duplicated on the homepage")

# Doorway-page guard: pages must not be near-identical templates.
bodies = []
for d in docs.values():
    body = d.split("<body>", 1)[1].split("<script>", 1)[0]
    bodies.append(re.sub(r"<[^>]+>", " ", body))
for i in range(len(bodies)):
    for j in range(i + 1, len(bodies)):
        a = set(re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{4,}", bodies[i]))
        b = set(re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{4,}", bodies[j]))
        overlap = len(a & b) / max(1, len(a | b))
        check(overlap < 0.55,
              f"{SLUGS[i]} vs {SLUGS[j]} content is distinct (Jaccard {overlap:.2f})")

print(("OK " if not failed else "FAILED ") + str(passed) + " checks, " +
      str(failed) + " failures")
sys.exit(1 if failed else 0)
