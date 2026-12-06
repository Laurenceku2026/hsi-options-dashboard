#!/bin/bash
# Run on Alibaba ECS (where Futu OpenD should run)
set -euo pipefail

echo "=== 1. OpenD / Futu process ==="
ps aux | grep -Ei 'opend|futu' | grep -v grep || echo "(no opend process found)"

echo ""
echo "=== 2. Port 11111 listening? ==="
ss -lntp 2>/dev/null | grep 11111 || netstat -lntp 2>/dev/null | grep 11111 || echo "(port 11111 not listening)"

echo ""
echo "=== 3. Local API smoke test ==="
APP_DIR="${APP_DIR:-/opt/hsi-options-dashboard}"
cd "$APP_DIR"
if [ ! -f .venv/bin/python ]; then
  echo "Run ecs_deploy_streamlit.sh first (or: apt install python3.12-venv && python3 -m venv .venv && pip install futu-api)"
  exit 1
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python3 - <<'PY'
from futu import OpenQuoteContext, RET_OK
ctx = OpenQuoteContext("127.0.0.1", 11111)
r, d = ctx.get_market_snapshot(["HK.800000"])
if r == RET_OK:
    print("OK, HSI last_price =", float(d["last_price"].iloc[0]))
else:
    print("FAIL", r, d)
ctx.close()
PY