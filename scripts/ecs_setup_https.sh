#!/bin/bash
# Idempotent Nginx + self-signed HTTPS for the HSI options dashboard on ECS.
#
# Usage (as root):  bash scripts/ecs_setup_https.sh
#
# Design notes
# ------------
# * Listens on 443 (TLS) and 80 (redirect to 443), proxying to the existing
#   Streamlit process on 127.0.0.1:8501. WebSocket Upgrade headers are
#   forwarded, which Streamlit needs for its live session.
# * Does NOT change the systemd unit: 8501 keeps listening on 0.0.0.0 so the
#   current URL keeps working. After the Aliyun security group allows 443,
#   close 8501 and rebind Streamlit to 127.0.0.1 to force HTTPS.
# * Self-signed certificate with an IP SAN. Browsers warn once; a real domain
#   can use Let's Encrypt instead (replace the two ssl_certificate* lines).
# * Contains no credentials. Certificate/key are generated on the server and
#   are excluded by .gitignore.
set -euo pipefail

HOST_IP="${HOST_IP:-115.29.227.169}"
STREAMLIT_PORT="${STREAMLIT_PORT:-8501}"
SSL_DIR="/etc/nginx/ssl"
CONF="/etc/nginx/sites-available/hsi-dashboard"

export DEBIAN_FRONTEND=noninteractive
if ! command -v nginx >/dev/null 2>&1; then
  apt-get update -qq
  apt-get install -y -qq nginx
fi

mkdir -p "$SSL_DIR"
if [ ! -s "$SSL_DIR/hsi-selfsigned.crt" ] || [ ! -s "$SSL_DIR/hsi-selfsigned.key" ]; then
  openssl req -x509 -nodes -newkey rsa:2048 -days 825 \
    -keyout "$SSL_DIR/hsi-selfsigned.key" \
    -out "$SSL_DIR/hsi-selfsigned.crt" \
    -subj "/C=HK/ST=HK/L=Hong Kong/O=HSI Options Dashboard/CN=$HOST_IP" \
    -addext "subjectAltName=IP:$HOST_IP,DNS:localhost" \
    -addext "extendedKeyUsage=serverAuth" \
    -addext "basicConstraints=CA:FALSE" >/dev/null 2>&1
  chmod 600 "$SSL_DIR/hsi-selfsigned.key"
  echo "Generated self-signed certificate for $HOST_IP"
fi

# 'map' must live in the http context; sites-enabled files are included there.
cat > "$CONF" <<'EOF'
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl default_server;
    listen [::]:443 ssl default_server;
    server_name _;

    ssl_certificate     /etc/nginx/ssl/hsi-selfsigned.crt;
    ssl_certificate_key /etc/nginx/ssl/hsi-selfsigned.key;
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_ciphers         HIGH:!aNULL:!MD5;
    ssl_session_cache   shared:SSL:10m;
    ssl_session_timeout 10m;

    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "no-referrer" always;

    client_max_body_size 32m;

    location / {
        proxy_pass http://127.0.0.1:__STREAMLIT_PORT__;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_read_timeout 86400;
        proxy_send_timeout 86400;
        proxy_buffering off;
    }
}
EOF
sed -i "s/__STREAMLIT_PORT__/$STREAMLIT_PORT/g" "$CONF"

# Avoid a duplicate default_server from the stock site.
rm -f /etc/nginx/sites-enabled/default
ln -sfn "$CONF" /etc/nginx/sites-enabled/hsi-dashboard

nginx -t
systemctl enable nginx >/dev/null 2>&1 || true
systemctl restart nginx
sleep 1

echo "--- local checks ---"
curl -s -o /dev/null -w "  http://127.0.0.1/ -> %{http_code} (redirect to %{redirect_url})\n" http://127.0.0.1/
curl -sk -o /dev/null -w "  https://127.0.0.1/_stcore/health -> %{http_code}\n" https://127.0.0.1/_stcore/health
curl -sk -o /dev/null -w "  https://127.0.0.1/ -> %{http_code}\n" https://127.0.0.1/

echo ""
echo "Nginx + HTTPS configured."
echo "NEXT: allow TCP 443 (and optionally 80) in the Aliyun ECS security group."
echo "      Until then https://$HOST_IP/ is unreachable from the public internet,"
echo "      while http://$HOST_IP:$STREAMLIT_PORT/ remains available."
echo "      After 443 works, close 8501 and set '--server.address=127.0.0.1'"
echo "      in /etc/systemd/system/hsi-streamlit.service to force HTTPS."
