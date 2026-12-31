#!/usr/bin/env python3
"""Publish site/apps to the ECS box and automatically ping IndexNow.

Run this whenever the public site changes (index.html, the three topic
directories, sitemap.xml, robots.txt or the IndexNow key). Only files whose
content actually changed are uploaded; when at least one changed, all sitemap
URLs are submitted to IndexNow so Bing / Copilot see the new version without
waiting for a recrawl.

    ECS_PW=... python scripts/ecs_deploy_site.py
    ECS_PW=... python scripts/ecs_deploy_site.py --no-indexnow
"""
from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITE = ROOT / "site" / "apps"
sys.path.insert(0, str(ROOT / "scripts"))

HOST = "115.29.227.169"
USER = "root"
DESTINATIONS = (
    "/var/www/hsi-apps",
    "/opt/hsi-options-dashboard/site/apps",
)
BASE_FILES = ("index.html", "sitemap.xml", "robots.txt")
TOPIC_SLUGS = ("dfss", "hsi-options", "life-tools")


def local_files() -> list[tuple[str, bytes]]:
    import re

    names = list(BASE_FILES)
    names += sorted(
        p.name for p in SITE.glob("*.txt")
        if re.fullmatch(r"[0-9a-f]{8,128}\.txt", p.name)
    )
    names += [f"{slug}/index.html" for slug in TOPIC_SLUGS]
    out = []
    for name in names:
        path = SITE / name
        if not path.is_file():
            raise RuntimeError(f"Missing local file: {path}")
        out.append((name, path.read_bytes()))
    return out


def deploy(files: list[tuple[str, bytes]], password: str) -> int:
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, password, timeout=25)
    sftp = client.open_sftp()
    changed = 0
    try:
        for folder in DESTINATIONS:
            for name, data in files:
                remote = f"{folder}/{name}"
                if "/" in name:
                    parent = remote.rsplit("/", 1)[0]
                    try:
                        sftp.stat(parent)
                    except IOError:
                        sftp.mkdir(parent)
                try:
                    existing = sftp.open(remote, "rb").read()
                except IOError:
                    existing = None
                if existing == data:
                    print(f"  = {remote} (unchanged)")
                    continue
                with sftp.open(remote, "wb") as fh:
                    fh.write(data)
                got = sftp.open(remote, "rb").read()
                ok = hashlib.md5(got).hexdigest() == hashlib.md5(data).hexdigest()
                print(f"  {'OK  ' if ok else 'FAIL'} {remote} ({len(got)} bytes)")
                if not ok:
                    raise RuntimeError(f"Verification failed for {remote}")
                changed += 1
        if changed:
            stdin, stdout, stderr = client.exec_command("nginx -t 2>&1 | tail -2", timeout=30)
            result = stdout.read().decode("utf-8", "replace").strip()
            print("nginx -t:", result or "(no output)")
    finally:
        sftp.close()
        client.close()
    return changed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-indexnow", action="store_true", help="skip the IndexNow ping")
    parser.add_argument("--force-indexnow", action="store_true", help="ping even if nothing changed")
    args = parser.parse_args()

    password = os.environ.get("ECS_PW")
    if not password:
        print("ERROR: set ECS_PW in the environment", file=sys.stderr)
        return 1

    files = local_files()
    print(f"Deploying {len(files)} files to {len(DESTINATIONS)} destinations")
    changed = deploy(files, password)
    print(f"Changed files: {changed}")

    if args.no_indexnow:
        print("IndexNow: skipped (--no-indexnow)")
        return 0
    if not changed and not args.force_indexnow:
        print("IndexNow: nothing changed, no ping sent")
        return 0

    import indexnow_submit

    print("IndexNow: site changed, notifying engines")
    return 0 if indexnow_submit.submit() else 1


if __name__ == "__main__":
    raise SystemExit(main())
