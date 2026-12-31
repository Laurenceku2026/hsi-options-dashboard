"""Checks the public-site SEO basics shipped from site/apps and site/legal.

Run: .venv/Scripts/python.exe scripts/test_site_seo.py
Pure stdlib; no network and no server needed.
"""
from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS = ROOT / "site" / "apps"
LEGAL = ROOT / "site" / "legal"
CANON = "https://www.techlife-suite.com/"

passed = failed = 0


def check(ok: bool, label: str) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print("FAIL: " + label)


robots = (APPS / "robots.txt").read_text(encoding="utf-8")
sitemap = (APPS / "sitemap.xml").read_text(encoding="utf-8")
home = (APPS / "index.html").read_text(encoding="utf-8")

# --- robots.txt -----------------------------------------------------------
check("User-agent: *" in robots, "robots.txt allows all agents")
check("Allow: /" in robots, "robots.txt allows the whole site")
check("Disallow: /" not in robots, "robots.txt does not block the whole site")
check("noindex" not in robots.lower(), "robots.txt has no noindex directive")
check(re.search(r"^Sitemap: " + re.escape(CANON) + r"sitemap\.xml\s*$",
                robots, re.M) is not None, "robots.txt points at the sitemap")

# --- sitemap.xml ----------------------------------------------------------
ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
tree = ET.fromstring(sitemap)
urls = [e.text for e in tree.findall("s:url/s:loc", ns)]
check(tree.tag == "{" + ns["s"] + "}urlset", "sitemap root is urlset")
check(len(urls) == 8, "sitemap lists 8 URLs (home + 3 topic directories + 4 legal)")
check(len(set(urls)) == len(urls), "sitemap has no duplicate URLs")
check(all(u.startswith(CANON) for u in urls), "every URL uses the canonical www origin")
check(urls[0] == CANON, "homepage is first in the sitemap")
check("/apps/" not in " ".join(urls), "duplicate /apps/ alias is not submitted")
check(all(re.match(r"^\d{4}-\d{2}-\d{2}$",
                   e.text or "") for e in tree.findall("s:url/s:lastmod", ns)),
      "lastmod values are ISO dates")
legal_pages = ["terms", "privacy", "refund", "disclaimer"]
for name in legal_pages:
    check(CANON + "legal/" + name + ".html" in urls, "sitemap includes " + name)

# --- homepage head --------------------------------------------------------
check('<link rel="canonical" href="' + CANON + '">' in home,
      "homepage has an absolute canonical")
check('name="robots"' in home and "noindex" not in home.lower(),
      "homepage is indexable")
check(home.count("og:") >= 7, "Open Graph tags present")
check('name="twitter:card"' in home, "Twitter card present")
ld = re.search(r'<script type="application/ld\+json">(.*?)</script>', home, re.S)
check(ld is not None, "JSON-LD block present")
if ld:
    data = json.loads(ld.group(1))
    check(data["@type"] == "WebSite", "JSON-LD is a WebSite")
    check(data["url"] == CANON, "JSON-LD url matches canonical")
    check(set(data["inLanguage"]) == {"zh-Hant", "en"}, "JSON-LD declares both languages")
    check(data["publisher"]["@type"] == "Organization", "JSON-LD has an Organization publisher")
    check(data["publisher"].get("alternateName") == "TechLife Suite",
          "JSON-LD publisher declares the brand variant")
    check(data["publisher"].get("url") == CANON, "JSON-LD publisher points at the canonical site")
    check("DFSS" in data.get("keywords", ""), "JSON-LD declares keywords")
    check(len(data.get("about", [])) >= 4, "JSON-LD lists topic entities")
meta_kw = re.search(r'<meta name="keywords" content="(.*?)">', home, re.S)
check(meta_kw is not None, "meta keywords tag present for Bing")
if meta_kw:
    check("Techlife Suite" in meta_kw.group(1) and "TechLife Suite" in meta_kw.group(1),
          "meta keywords include both brand spellings")
    check("DFSS" in meta_kw.group(1) and "Engineering Toolset" in meta_kw.group(1),
          "meta keywords carry core topics")
check("data-auto-lang" in home and "navigator.languages" in home,
      "browser-language bootstrap still present")

# --- app launch links -----------------------------------------------------
launch_tags = re.findall(r'<a class="(?:launch|cta)"[^>]*>', home)
check(len(launch_tags) >= 8, "homepage lists the app launch links")
check(all('target="_blank"' in tag for tag in launch_tags),
      "every app launch/CTA opens in a new window")
check(all('rel="noopener' in tag for tag in launch_tags),
      "every app launch/CTA neutralises window.opener")
check('href="https://hsi.techlife-suite.com/" target="_blank"' in home,
      "self-hosted HSI dashboard opens in a new window")

# --- keyword coverage -----------------------------------------------------
KEYWORDS = ("DFSS", "Engineering Toolset", "Investment HSI Options", "恆指期權",
            "香港賽馬", "六合彩", "雙色球", "八字流年", "紫微斗數")
for kw in KEYWORDS:
    check(kw in home, "homepage contains keyword " + kw)
title = re.search(r"<title>(.*?)</title>", home, re.S).group(1)
check("DFSS" in title and "Engineering Toolset" in title, "title carries core keywords")
desc = re.search(r'<meta name="description" content="(.*?)">', home, re.S).group(1)
check(all(kw in desc for kw in ("DFSS", "Engineering Toolset", "Investment HSI Options",
                                "香港賽馬", "六合彩", "雙色球", "八字流年", "紫微斗數")),
      "description carries the full keyword set")
check('id="topics"' in home and "主題索引" in home, "visible topic index section present")
check(home.count('class="topic-kw"') >= 4, "topic index is a content list, not a tag cloud")
check("香港赛马" in home and "双色球" in home and "紫微斗数" in home,
      "simplified-Chinese keyword variants covered")
check("data-en=" in home, "topic index stays bilingual")
check("<title>" in home and "<title>Techlife Suite | 首頁</title>" not in home,
      "title is descriptive rather than generic")
check(tree.find("s:url/s:lastmod", ns).text == "2026-12-27", "homepage lastmod is current")

# --- topic directories ----------------------------------------------------
TOPICS = {
    "dfss": ("DFSS Engineering Toolset", "Design for Six Sigma"),
    "hsi-options": ("Investment HSI Options", "恆指期權"),
    "life-tools": ("香港賽馬", "八字流年"),
}
for slug, (title_kw, desc_kw) in TOPICS.items():
    url = CANON + slug + "/"
    p = APPS / slug / "index.html"
    check(p.is_file(), slug + " directory page exists")
    if not p.is_file():
        continue
    s = p.read_text(encoding="utf-8")
    check(url in urls, slug + " is listed in the sitemap")
    check('<link rel="canonical" href="' + url + '">' in s,
          slug + " canonical matches the sitemap")
    check('name="robots"' in s and "noindex" not in s.lower(), slug + " is indexable")
    t = re.search(r"<title>(.*?)</title>", s, re.S).group(1)
    check(title_kw in t, slug + " title carries its own topic")
    check(t != title, slug + " title is unique against the homepage")
    d = re.search(r'<meta name="description" content="(.*?)">', s, re.S).group(1)
    check(desc_kw in d, slug + " description carries its own topic")
    mk = re.search(r'<meta name="keywords" content="(.*?)">', s, re.S)
    check(mk is not None and (title_kw in mk.group(1) or desc_kw in mk.group(1)),
          slug + " keywords are page-specific")
    j = re.search(r'<script type="application/ld\+json">(.*?)</script>', s, re.S)
    check(j is not None, slug + " ships JSON-LD")
    if j:
        jd = json.loads(j.group(1))
        check(jd["@type"] == "CollectionPage", slug + " JSON-LD is a CollectionPage")
        check(jd["url"] == url, slug + " JSON-LD url matches canonical")
        check(jd["mainEntity"]["numberOfItems"] >= 2, slug + " JSON-LD lists its tools")
        check(jd["isPartOf"]["url"] == CANON, slug + " JSON-LD links back to the site")
    check('class="method-kw"' in s, slug + " has a method index")
    check('id="more"' in s, slug + " cross-links the other directories")
    check(all('href="/' + other + '/"' in s for other in TOPICS),
          slug + " nav covers all three directories")
    check("data-en=" in s and "navigator.languages" in s, slug + " stays bilingual")
    check('<link rel="stylesheet"' not in s and "<script src=" not in s,
          slug + " is self-contained (no external CSS/JS)")
    check('href="/' + slug + '/"' in home, "homepage links to " + slug)

# --- legal pages ----------------------------------------------------------
for name in legal_pages:
    p = LEGAL / (name + ".html")
    html = p.read_text(encoding="utf-8")
    want = CANON + "legal/" + name + ".html"
    check('<link rel="canonical" href="' + want + '">' in html,
          name + " canonical matches sitemap")
    check("noindex" not in html.lower(), name + " is indexable")
    check('name="description"' in html, name + " has a description")

print(("OK " if not failed else "FAILED ") + str(passed) + " checks, " +
      str(failed) + " failures")
sys.exit(1 if failed else 0)
