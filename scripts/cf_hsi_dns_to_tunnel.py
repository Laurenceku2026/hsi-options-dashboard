#!/usr/bin/env python3
"""Repair hsi.techlife-suite.com so it terminates TLS at the Cloudflare edge.

Run on the ECS, using the Zone:DNS Edit token already stored for certbot at
/etc/letsencrypt/cloudflare.ini. Only the ``hsi`` DNS record is touched; the
``www`` and ``hooks`` records are read but never modified.

Why: an Alibaba Cloud mainland ECS rejects unfiled domains on 80/443
(403 "Non-compliance ICP Filing" over HTTP, TLS RST on SNI). The dashboard is
meant to be an orange-cloud CNAME onto the existing ``hsi-webhook`` Cloudflared
Tunnel, whose Public Hostname already routes to http://127.0.0.1:8080 on the
ECS. That path never exposes the domain to the origin's 80/443 listener.

Usage:
  python3 cf_hsi_dns_to_tunnel.py status
  python3 cf_hsi_dns_to_tunnel.py to-tunnel
  python3 cf_hsi_dns_to_tunnel.py to-direct      # rollback only
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

ZONE_NAME = "techlife-suite.com"
HSI = "hsi.techlife-suite.com"
WWW = "www.techlife-suite.com"
HOOKS = "hooks.techlife-suite.com"
DIRECT_IP = "115.29.227.169"
TOKEN_FILE = "/etc/letsencrypt/cloudflare.ini"
BASE = "https://api.cloudflare.com/client/v4"


def token() -> str:
    for line in open(TOKEN_FILE, encoding="utf-8"):
        if "dns_cloudflare_api_token" in line and "=" in line:
            return line.split("=", 1)[1].strip()
    raise SystemExit("no dns_cloudflare_api_token in " + TOKEN_FILE)


H = {"Authorization": "Bearer " + token(), "Content-Type": "application/json"}


def api(path: str, method: str = "GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, headers=H, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as f:
            return json.loads(f.read())
    except urllib.error.HTTPError as e:
        raise SystemExit("API %s %s -> HTTP %s: %s" % (
            method, path, e.code, e.read().decode()[:400]))


def zone_id() -> str:
    r = api("/zones?name=" + ZONE_NAME)
    if not r.get("result"):
        raise SystemExit("zone not found")
    return r["result"][0]["id"]


def record(zid: str, name: str):
    r = api("/zones/%s/dns_records?name=%s" % (zid, name))
    return (r.get("result") or [None])[0]


def show(r):
    if not r:
        return "MISSING"
    return "%s %s -> %s proxied=%s ttl=%s id=%s" % (
        r["type"], r["name"], r["content"], r.get("proxied"), r.get("ttl"), r["id"])


def put(zid: str, rec, body: dict):
    if rec:
        r = api("/zones/%s/dns_records/%s" % (zid, rec["id"]), "PUT", body)
    else:
        r = api("/zones/%s/dns_records" % zid, "POST", body)
    if not r.get("success"):
        raise SystemExit("update failed: " + json.dumps(r)[:400])


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd not in ("status", "to-tunnel", "to-direct"):
        raise SystemExit(__doc__)
    zid = zone_id()
    hsi = record(zid, HSI)
    www = record(zid, WWW)
    hooks = record(zid, HOOKS)
    print("BEFORE hsi  :", show(hsi))
    print("       www  :", show(www))
    print("       hooks:", show(hooks))
    if cmd == "status":
        return

    if cmd == "to-tunnel":
        if not hooks or not str(hooks.get("content", "")).endswith(".cfargotunnel.com"):
            raise SystemExit("cannot derive tunnel target from hooks CNAME")
        body = {"type": "CNAME", "name": "hsi", "content": hooks["content"],
                "proxied": True, "ttl": 1}
    else:
        body = {"type": "A", "name": "hsi", "content": DIRECT_IP,
                "proxied": False, "ttl": 1}
    put(zid, hsi, body)
    print("AFTER  hsi  :", show(record(zid, HSI)))
    print("       www  :", show(record(zid, WWW)))
    print("       hooks:", show(record(zid, HOOKS)))


if __name__ == "__main__":
    main()
