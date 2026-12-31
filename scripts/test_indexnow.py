#!/usr/bin/env python3
"""Static checks for the IndexNow key, payload and automatic deploy hook."""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import indexnow_submit as ix
import ecs_deploy_site as deploy

PASS = 0
FAIL = 0


def check(cond: bool, label: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("FAIL:", label)


key, filename = ix.find_key()
check(bool(re.fullmatch(r"[0-9a-f]{8,128}\.txt", filename)), "key filename is 8-128 lowercase hex + .txt")
check((ix.SITE / filename).read_text(encoding="utf-8").strip() == key, "key file content equals the filename stem")
check(ix.HOST == "www.techlife-suite.com", "host matches the canonical www domain")
check(ix.BASE == "https://www.techlife-suite.com", "canonical base is https + www")

urls = ix.sitemap_urls()
check(len(urls) == 8, "sitemap yields eight URLs")
check(all(u.startswith(ix.BASE) for u in urls), "every submitted URL belongs to this host")
check(urls[0] == ix.BASE + "/", "homepage is first in the URL list")

body = ix.payload(key, urls)
check(body["host"] == ix.HOST, "payload has host")
check(body["key"] == key, "payload has the published key")
check(body["keyLocation"] == f"{ix.BASE}/{filename}", "keyLocation points at the published key file")
check(body["urlList"] == urls, "urlList matches the sitemap")
check(json.loads(json.dumps(body)) == body, "payload is JSON-serialisable")

check("https://api.indexnow.org/indexnow" in ix.ENDPOINTS, "broadcast endpoint configured")
check("https://www.bing.com/indexnow" in ix.ENDPOINTS, "Bing fallback endpoint configured")
check("json.dumps" in pathlib.Path(ix.__file__).read_text(encoding="utf-8"), "payload is sent as JSON")
check('"Content-Type": "application/json; charset=utf-8"' in pathlib.Path(ix.__file__).read_text(encoding="utf-8"),
      "JSON content type is set")

deploy_src = pathlib.Path(deploy.__file__).read_text(encoding="utf-8")
check('os.environ.get("ECS_PW")' in deploy_src, "deploy reads the password from the environment, not a file")
check("indexnow_submit.submit()" in deploy_src, "deploy pings IndexNow")
check("if not changed and not args.force_indexnow" in deploy_src, "no ping when nothing changed")
check('"--no-indexnow"' in deploy_src and '"--force-indexnow"' in deploy_src, "ping can be skipped or forced")
check("/var/www/hsi-apps" in deploy.DESTINATIONS, "deploy targets the live webroot")
check("/opt/hsi-options-dashboard/site/apps" in deploy.DESTINATIONS, "deploy keeps the ECS repo copy in sync")
check("nginx -t" in deploy_src, "nginx config is checked after a change")

local = dict(deploy.local_files())
expected = {"index.html", "sitemap.xml", "robots.txt", filename,
            "dfss/index.html", "hsi-options/index.html", "life-tools/index.html"}
check(set(local) == expected, "deploy includes the key file and all three topic directories")
check(local[filename].decode("ascii") == key, "deployed key file carries the key")
check(b"<loc>" in local["sitemap.xml"], "deployed sitemap is XML")
check(b"<dfss/" not in local["sitemap.xml"] and b"/dfss/" in local["sitemap.xml"],
      "deployed sitemap lists the topic directories")
check("sftp.mkdir(parent)" in deploy_src, "deploy creates remote topic directories")

out = subprocess.run(
    [sys.executable, str(ROOT / "scripts" / "indexnow_submit.py"), "--dry-run"],
    capture_output=True, text=True, check=True,
).stdout
check('"key": "' + key + '"' in out, "dry-run prints the key")
check('"urlList"' in out and '"host": "www.techlife-suite.com"' in out, "dry-run prints a valid payload preview")

print(f"IndexNow checks: {PASS} passed, {FAIL} failed")
raise SystemExit(1 if FAIL else 0)
