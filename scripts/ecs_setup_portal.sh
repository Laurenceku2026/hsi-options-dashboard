#!/usr/bin/env bash
# Make the root/www host (and any future grey-cloud subdomain) serve the static
# portal page on ECS, backed by a wildcard Let's Encrypt certificate.
# Idempotent: safe to run repeatedly.
set -euo pipefail

CONF=/etc/nginx/sites-available/hsi-dashboard
CERTDIR=/etc/letsencrypt/live/techlife-suite.com
CRED=/etc/letsencrypt/cloudflare.ini
BACKUP="${CONF}.bak.$(date +%Y%m%d%H%M%S)"
PORTAL_ROOT=/var/www/hsi-apps

echo "[1/4] wildcard certificate (DNS-01 via existing Cloudflare token)"
if [[ ! -f "$CERTDIR/fullchain.pem" ]]; then
    certbot certonly --non-interactive \
        --dns-cloudflare --dns-cloudflare-credentials "$CRED" \
        --dns-cloudflare-propagation-seconds 30 \
        --key-type ecdsa --cert-name techlife-suite.com \
        -d 'techlife-suite.com' -d '*.techlife-suite.com'
else
    echo "    already present: $(openssl x509 -in "$CERTDIR/fullchain.pem" -noout -subject -dates | tr '\n' ' ')"
fi

echo "[2/4] backup nginx config"
cp -a "$CONF" "$BACKUP"
echo "    $BACKUP"

echo "[3/4] rewrite default_server to serve the static portal"
python3 - <<'PY'
import re
p = '/etc/nginx/sites-available/hsi-dashboard'
s = open(p, encoding='utf-8').read()
start = s.index('server {\n    listen 443 ssl default_server;')
end = s.index('\n}\n', start) + 3
block = s[start:end]
if '/etc/letsencrypt/live/techlife-suite.com/fullchain.pem' not in block:
    block = block.replace('/etc/nginx/ssl/hsi-selfsigned.crt',
                           '/etc/letsencrypt/live/techlife-suite.com/fullchain.pem')
    block = block.replace('/etc/nginx/ssl/hsi-selfsigned.key',
                          '/etc/letsencrypt/live/techlife-suite.com/privkey.pem')
if 'snippets/hsi-apps.conf' not in block:
    block = block.replace('    client_max_body_size 32m;\n',
                          '    client_max_body_size 32m;\n\n'
                          '    include snippets/hsi-apps.conf;\n'
                          '    include snippets/hsi-legal.conf;\n')
newloc = ('    location / {\n'
          '        root /var/www/hsi-apps;\n'
          '        index index.html;\n'
          '        add_header Cache-Control "no-cache";\n'
          '    }\n')
block, n = re.subn(r'    location / \{.*?\n    \}\n', newloc, block, count=1, flags=re.S)
assert n == 1, 'failed to replace default location /'
open(p, 'w', encoding='utf-8').write(s[:start] + block + s[end:])
print('    default_server updated')
PY

echo "[4/4] validate and reload"
if ! nginx -t 2>&1; then
    echo "nginx -t FAILED, rolling back"
    cp -a "$BACKUP" "$CONF"
    nginx -t 2>&1
    exit 1
fi
systemctl reload nginx
echo "    reloaded"

echo "== self-check =="
for host in www.techlife-suite.com techlife-suite.com hsi.techlife-suite.com; do
    printf '%-38s ' "$host"
    curl --noproxy '*' -sS -o /dev/null -w '%{http_code} %{size_download}B\n' \
        --resolve "$host:443:127.0.0.1" "https://$host/" || echo FAIL
done
echo "== wildcard SAN =="
openssl x509 -in "$CERTDIR/fullchain.pem" -noout -ext subjectAltName
