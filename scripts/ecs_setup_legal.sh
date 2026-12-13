#!/usr/bin/env bash
# Publish the four public legal pages on the ECS box and wire them into the
# existing 443 server block for hsi.techlife-suite.com.
#
# Safe to run repeatedly. Backs up the nginx config, verifies with `nginx -t`
# and rolls back automatically if the check fails.
set -euo pipefail

ROOT="${1:-/opt/hsi-options-dashboard}"
WEBROOT="/var/www/hsi-legal"
SNIPPET="/etc/nginx/snippets/hsi-legal.conf"
STAMP="$(date +%Y%m%d-%H%M%S)"

if [[ ! -d "$ROOT/site/legal" ]]; then
  echo "ERROR: $ROOT/site/legal not found (deploy the repo first)" >&2
  exit 1
fi
if ! command -v nginx >/dev/null 2>&1; then
  echo "ERROR: nginx not installed" >&2
  exit 1
fi

# 1. Static files (only the four pages + shared stylesheet are copied).
install -d -m 755 "$WEBROOT" "$WEBROOT/assets"
install -m 644 "$ROOT"/site/legal/*.html "$WEBROOT/"
install -m 644 "$ROOT"/site/legal/assets/style.css "$WEBROOT/assets/"

# 2. Nginx snippet. `alias` maps /legal/... to the static directory.
install -d -m 755 "$(dirname "$SNIPPET")"
cat > "$SNIPPET" <<'NGINX'
location ^~ /legal/ {
    alias /var/www/hsi-legal/;
    index terms.html;
    add_header Cache-Control "public, max-age=3600";
}
NGINX
chmod 644 "$SNIPPET"

# 3. Locate the config holding the domain's 443 server block. Resolve the
#    symlink: sites-enabled entries are links, and a backup left in that
#    directory would make nginx load the same config twice.
CONF=""
for f in /etc/nginx/sites-enabled/* /etc/nginx/sites-available/* /etc/nginx/conf.d/*.conf; do
  [[ -f "$f" ]] || continue
  if grep -q "server_name hsi.techlife-suite.com;" "$f"; then CONF="$(readlink -f "$f")"; break; fi
done
if [[ -z "$CONF" ]]; then
  echo "ERROR: no nginx config with server_name hsi.techlife-suite.com" >&2
  exit 1
fi
BACKUP="/root/hsi-nginx-backup-${STAMP}.conf"
echo "Using nginx config: $CONF (backup: $BACKUP)"

if grep -q "snippets/hsi-legal.conf" "$CONF"; then
  echo "include already present, skipping insert"
else
  cp -a "$CONF" "$BACKUP"
  python3 - "$CONF" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
needle = "server_name hsi.techlife-suite.com;"
i = s.find(needle)
if i < 0:
    sys.exit("server_name not found")
# Indent of the server_name line, reused for the include line.
line_start = s.rfind("\n", 0, i) + 1
indent = s[line_start:i]
end = s.find("\n", i)
s = s[:end + 1] + indent + "include snippets/hsi-legal.conf;\n" + s[end + 1:]
open(p, "w", encoding="utf-8").write(s)
PY
  if ! nginx -t 2>&1; then
    echo "nginx -t FAILED, restoring backup" >&2
    cp -a "$BACKUP" "$CONF"
    nginx -t >/dev/null 2>&1 || true
    exit 1
  fi
fi

nginx -t
systemctl reload nginx

echo "--- checking ---"
for page in terms privacy refund disclaimer; do
  code=$(curl -s -o /dev/null -w '%{http_code}' --resolve "hsi.techlife-suite.com:443:127.0.0.1" "https://hsi.techlife-suite.com/legal/${page}.html")
  echo "https://hsi.techlife-suite.com/legal/${page}.html -> ${code}"
done
