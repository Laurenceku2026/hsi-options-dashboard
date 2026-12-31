#!/usr/bin/env python3
"""Notify IndexNow engines after the public site changes.

IndexNow is an open ping protocol supported by Bing, Yandex, Seznam and Naver.
The key is published at https://www.techlife-suite.com/<key>.txt and the same
key is sent in the JSON payload so the engines can verify ownership.

Usage:
    python scripts/indexnow_submit.py                 # submit all sitemap URLs
    python scripts/indexnow_submit.py --dry-run       # show the payload only
    python scripts/indexnow_submit.py --only /        # submit a single URL
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITE = ROOT / "site" / "apps"
HOST = "www.techlife-suite.com"
BASE = f"https://{HOST}"
# api.indexnow.org broadcasts to every participating engine; the Bing endpoint
# is kept as a fallback in case the shared endpoint is unreachable.
ENDPOINTS = (
    "https://api.indexnow.org/indexnow",
    "https://www.bing.com/indexnow",
)
KEY_NAME = re.compile(r"^[0-9a-f]{8,128}\.txt$")


def find_key() -> tuple[str, str]:
    """Return (key, filename) from the published key file in site/apps."""
    for path in sorted(SITE.glob("*.txt")):
        if not KEY_NAME.fullmatch(path.name):
            continue
        key = path.stem
        if path.read_text(encoding="utf-8").strip() == key:
            return key, path.name
    raise RuntimeError("No valid IndexNow key file found in site/apps")


def sitemap_urls() -> list[str]:
    """All absolute URLs belonging to this host, in sitemap order."""
    xml = (SITE / "sitemap.xml").read_text(encoding="utf-8")
    urls = [u.strip() for u in re.findall(r"<loc>\s*([^<]+?)\s*</loc>", xml)]
    urls = [u for u in urls if re.match(rf"^https://{re.escape(HOST)}(/|$)", u)]
    if not urls:
        raise RuntimeError("No URLs for this host found in sitemap.xml")
    return urls


def payload(key: str, urls: list[str]) -> dict:
    return {
        "host": HOST,
        "key": key,
        "keyLocation": f"{BASE}/{key}.txt",
        "urlList": urls,
    }


def post(body: dict, endpoint: str) -> tuple[int, str]:
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")[:300]


def submit(urls: list[str] | None = None, dry_run: bool = False) -> bool:
    key, filename = find_key()
    url_list = urls or sitemap_urls()
    body = payload(key, url_list)

    if dry_run:
        print(json.dumps(body, ensure_ascii=False, indent=2))
        print(f"(key file: site/apps/{filename}; endpoints: {', '.join(ENDPOINTS)})")
        return True

    print(f"IndexNow: {len(url_list)} URLs, key {filename}")
    last_error = ""
    for endpoint in ENDPOINTS:
        try:
            status, text = post(body, endpoint)
            ok = 200 <= status < 300
            print(f"  {endpoint} -> {status} {text.strip()[:120]}")
            if ok:
                return True
            last_error = f"HTTP {status} {text.strip()[:120]}"
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code} {exc.read().decode('utf-8', 'replace')[:120]}"
            print(f"  {endpoint} -> {last_error}")
        except Exception as exc:  # network / timeout: try the next endpoint
            last_error = f"{type(exc).__name__}: {exc}"
            print(f"  {endpoint} -> {last_error}")
    print(f"IndexNow failed: {last_error}", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Ping IndexNow after a site change")
    parser.add_argument("--dry-run", action="store_true", help="print payload without sending")
    parser.add_argument("--only", action="append", default=[], help="submit only this path or URL (repeatable)")
    args = parser.parse_args()

    urls = None
    if args.only:
        urls = [u if u.startswith("http") else BASE + "/" + u.lstrip("/") for u in args.only]
    return 0 if submit(urls, dry_run=args.dry_run) else 1


if __name__ == "__main__":
    raise SystemExit(main())
