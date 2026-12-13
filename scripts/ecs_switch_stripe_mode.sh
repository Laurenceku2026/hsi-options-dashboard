#!/usr/bin/env bash
# Idempotent switch of /etc/hsi-dashboard/stripe.env between Stripe test / live.
#
# On the ECS box, as root:
#   STRIPE_SECRET_KEY='<key>' STRIPE_WEBHOOK_SECRET='<whsec>' \
#     HSI_PUBLIC_BASE_URL='https://...' bash scripts/ecs_switch_stripe_mode.sh live
#
#   STRIPE_SECRET_KEY='<test key>' STRIPE_WEBHOOK_SECRET='<test whsec>' \
#     bash scripts/ecs_switch_stripe_mode.sh test      # rollback
#
# No secret is stored in this file: values are passed only via the environment.
# Local dry-run (no systemd / network needed):
#   STRIPE_ENV_FILE=/tmp/stripe.env DRY_RUN=1 STRIPE_SECRET_KEY=rk_live_dummy \
#     STRIPE_WEBHOOK_SECRET=whsec_dummy HSI_PUBLIC_BASE_URL=https://example.com \
#     bash scripts/ecs_switch_stripe_mode.sh live
set -euo pipefail

ENV_FILE="${STRIPE_ENV_FILE:-/etc/hsi-dashboard/stripe.env}"
MODE="${1:-}"
KEY="${STRIPE_SECRET_KEY:-}"
WHSEC="${STRIPE_WEBHOOK_SECRET:-}"
BASE="${HSI_PUBLIC_BASE_URL:-}"

if [[ "$MODE" != "live" && "$MODE" != "test" ]]; then
  echo "usage: $0 live|test" >&2
  exit 2
fi
if [[ ! -f "$ENV_FILE" ]]; then
  echo "ERROR: $ENV_FILE not found" >&2
  exit 1
fi
if [[ "$MODE" == "live" ]]; then
  [[ "$KEY" == rk_live_* || "$KEY" == sk_live_* ]] || {
    echo "ERROR: STRIPE_SECRET_KEY must be a live key" >&2; exit 2; }
else
  [[ "$KEY" == rk_test_* || "$KEY" == sk_test_* ]] || {
    echo "ERROR: STRIPE_SECRET_KEY must be a test key" >&2; exit 2; }
fi
[[ "$WHSEC" == whsec_* ]] || {
  echo "ERROR: STRIPE_WEBHOOK_SECRET missing or malformed" >&2; exit 2; }

if [[ "$MODE" == "live" && -z "$BASE" ]]; then
  echo "WARNING: live mode should set HSI_PUBLIC_BASE_URL to a publicly reachable https URL." >&2
  echo "         Falling back to the value already present in $ENV_FILE." >&2
fi
if [[ "$MODE" == "live" && -n "$BASE" && "$BASE" != https://* ]]; then
  echo "ERROR: HSI_PUBLIC_BASE_URL must be https in live mode (Stripe requires an https success_url)." >&2
  exit 2
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
cp -a "$ENV_FILE" "${ENV_FILE}.bak-${STAMP}"
echo "backup: ${ENV_FILE}.bak-${STAMP}"

"${PYTHON_BIN:-python3}" - "$ENV_FILE" "$MODE" "$KEY" "$WHSEC" "$BASE" <<'PY'
import sys
p, mode, key, whsec, base = sys.argv[1:6]
updates = {"STRIPE_MODE": mode, "STRIPE_SECRET_KEY": key, "STRIPE_WEBHOOK_SECRET": whsec}
if base:
    updates["HSI_PUBLIC_BASE_URL"] = base
lines = open(p, encoding="utf-8").read().splitlines()
seen, out = set(), []
for line in lines:
    s = line.strip()
    # A commented-out "# KEY=..." (template style) is enabled in place instead
    # of leaving a stale comment plus a duplicate appended line.
    candidate = ""
    if s.startswith("#") and "=" in s:
        candidate = s[1:].strip().split("=", 1)[0].strip()
    elif s and "=" in s:
        candidate = s.split("=", 1)[0].strip()
    if candidate in updates and candidate not in seen:
        out.append("%s=%s" % (candidate, updates[candidate]))
        seen.add(candidate)
        continue
    out.append(line)
for k, v in updates.items():
    if k not in seen:
        out.append("%s=%s" % (k, v))
open(p, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
chmod 600 "$ENV_FILE"

if [[ "${DRY_RUN:-0}" == "1" ]]; then
  echo "DRY_RUN=1: env file rewritten, skipping systemd restart / verification."
  exit 0
fi

echo "--- EnvironmentFile injections ---"
systemctl cat hsi-streamlit 2>/dev/null | grep -E 'EnvironmentFile=' || true
systemctl cat hsi-stripe-webhook 2>/dev/null | grep -E 'EnvironmentFile=' || true

echo "--- restart ---"
systemctl restart hsi-stripe-webhook hsi-streamlit
sleep 3
systemctl is-active hsi-stripe-webhook hsi-streamlit

echo "--- webhook health ---"
curl -fsS http://127.0.0.1:4242/health || true
echo

echo "--- effective service environment (secrets redacted) ---"
# Reading /proc/<pid>/environ is required: a plain "python -c" shell has no
# EnvironmentFile injection and would misleadingly report mode=test / ready=False.
PID="$(systemctl show -p MainPID --value hsi-streamlit)"
tr '\0' '\n' < "/proc/$PID/environ" | "${PYTHON_BIN:-python3}" -c "
import sys
env = dict(l.split('=', 1) for l in sys.stdin.read().splitlines() if '=' in l)
k = env.get('STRIPE_SECRET_KEY', '')
kind = 'live' if k.startswith(('rk_live_', 'sk_live_')) else ('test' if k.startswith(('rk_test_', 'sk_test_')) else 'unset')
print('mode=%s key_kind=%s webhook_secret_set=%s base=%s' % (
    env.get('STRIPE_MODE', '(unset)'), kind,
    bool(env.get('STRIPE_WEBHOOK_SECRET')), env.get('HSI_PUBLIC_BASE_URL', '(unset)')))
"

echo "--- webhook signature check with the active secret ---"
HSI_TEST_WHSEC="$WHSEC" "${PYTHON_BIN:-python3}" - <<'PY'
import os, hmac, hashlib, time, json, urllib.request, urllib.error
secret = os.environ["HSI_TEST_WHSEC"]
body = json.dumps({"id": "evt_local_verify_switch", "type": "ping.hsi_verify",
                   "data": {"object": {}}})
t = int(time.time())
sig = hmac.new(secret.encode(), ("%d.%s" % (t, body)).encode(), hashlib.sha256).hexdigest()
req = urllib.request.Request("http://127.0.0.1:4242/stripe/webhook", data=body.encode(),
    headers={"Stripe-Signature": "t=%d,v1=%s" % (t, sig), "Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=10) as r:
        print("verify POST ->", r.status, r.read().decode())
except urllib.error.HTTPError as e:
    print("verify POST ->", e.code, e.read().decode())
PY

echo "Done. Rollback: supply the TEST key and TEST whsec and rerun with 'test'."
