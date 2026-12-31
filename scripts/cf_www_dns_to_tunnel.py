#!/usr/bin/env python3
"""Switch www.techlife-suite.com between direct A and Cloudflared Tunnel CNAME.

Run on the ECS, using the Zone:DNS Edit token already stored for certbot at
/etc/letsencrypt/cloudflare.ini. It never touches any other DNS record.

Note: hsi.techlife-suite.com is also an orange-cloud CNAME onto the same
hsi-webhook tunnel (managed by cf_hsi_dns_to_tunnel.py). A grey-cloud A record
for hsi is no longer viable: the Alibaba ECS rejects unfiled domains on SNI.

Usage:
  python3 cf_www_dns_to_tunnel.py status
  python3 cf_www_dns_to_tunnel.py to-tunnel
  python3 cf_www_dns_to_tunnel.py to-direct
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

ZONE_NAME = "techlife-suite.com"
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


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd not in ("status", "to-tunnel", "to-direct"):
        raise SystemExit(__doc__)
    zid = zone_id()
    www = record(zid, WWW)
    hooks = record(zid, HOOKS)
    print("BEFORE www :", show(www))
    print("       hooks:", show(hooks))
    if cmd == "status":
        return
    if not www:
        raise SystemExit("www record missing; create it in Cloudflare first")
    if cmd == "to-tunnel":
        if not hooks or not str(hooks.get("content", "")).endswith(".cfargotunnel.com"):
            raise SystemExit("cannot derive tunnel target from hooks CNAME")
        body = {"type": "CNAME", "name": "www", "content": hooks["content"],
                "proxied": True, "ttl": 1}
    else:
        body = {"type": "A", "name": "www", "content": DIRECT_IP,
                "proxied": False, "ttl": 1}
    r = api("/zones/%s/dns_records/%s" % (zid, www["id"]), "PUT", body)
    if not r.get("success"):
        raise SystemExit("update failed: " + json.dumps(r)[:400])
    print("AFTER  www :", show(record(zid, WWW)))


if __name__ == "__main__":
    main()
