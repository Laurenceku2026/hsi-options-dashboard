#!/usr/bin/env bash
# Create the loopback HTTP origin used by the Cloudflared Tunnel public hostname
# www.techlife-suite.com. Safe to run repeatedly.
#
# Why a dedicated port: the existing 127.0.0.1:8080 origin belongs to
# hsi.techlife-suite.com (Streamlit). Keeping them separate means switching the
# www portal to the Cloudflare edge can never break the HSI dashboard.
#
# Cloudflare One -> Networks -> Tunnels -> hsi-webhook -> Public Hostname:
#   Hostname: www.techlife-suite.com
#   Service:  HTTP 127.0.0.1:8081
set -euo pipefail

CONF="/etc/nginx/sites-available/hsi-apps-tunnel"
LINK="/etc/nginx/sites-enabled/hsi-apps-tunnel"

cat > "$CONF" <<'NGINX'
# Plain-HTTP origin for Cloudflared Tunnel Public Hostname www.techlife-suite.com.
# Serves the static portal (index/robots/sitemap) and the four legal pages.
# 127.0.0.1:8080 is reserved for hsi.techlife-suite.com - do not touch it.
server {
    listen 127.0.0.1:8081;
    server_name _;

    root /var/www/hsi-apps;
    index index.html;

    # Cloudflare respects origin cache headers; the portal is updated in place.
    add_header Cache-Control "no-cache" always;

    location / {
        try_files $uri $uri/ =404;
    }

    location ^~ /legal/ {
        alias /var/www/hsi-legal/;
        index terms.html;
    }
}
NGINX

if [ ! -L "$LINK" ]; then
    ln -s "$CONF" "$LINK"
fi

nginx -t
systemctl reload nginx
echo "8081 origin ready"

for p in / /robots.txt /sitemap.xml /legal/terms.html /legal/privacy.html /legal/refund.html /legal/disclaimer.html; do
    printf "%-32s " "$p"
    curl -s -o /dev/null -w "%{http_code} %{content_type}\n" "http://127.0.0.1:8081$p"
done
