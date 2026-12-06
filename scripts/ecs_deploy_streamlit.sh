#!/bin/bash
# Run on the same Ubuntu ECS where Futu OpenD is already running (port 11111).
# Usage: sudo bash ecs_deploy_streamlit.sh
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/hsi-options-dashboard}"
REPO="${REPO:-https://github.com/Laurenceku2026/hsi-options-dashboard.git}"
PORT="${STREAMLIT_PORT:-8501}"

apt-get update -qq
# Ubuntu 24.04 needs the versioned venv package (ensurepip)
apt-get install -y -qq python3 python3-pip python3-venv python3.12-venv git 2>/dev/null \
  || apt-get install -y -qq python3 python3-pip python3-venv git

if [ ! -d "$APP_DIR/.git" ]; then
  git clone "$REPO" "$APP_DIR"
else
  git -C "$APP_DIR" pull --ff-only
fi

cd "$APP_DIR"
python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt

mkdir -p .streamlit data
if [ ! -f .streamlit/secrets.toml ]; then
  cat > .streamlit/secrets.toml <<'EOF'
FUTU_HOST = "127.0.0.1"
FUTU_PORT = 11111
UNDERLYING_CODE = "HK.800000"
USE_MOCK_DATA = false
ENABLE_LIVE_OPEND = true
OPEND_CONNECT_TIMEOUT = 45
# DEEPSEEK_API_KEY = "sk-..."
# DEEPSEEK_BASE_URL = "https://api.deepseek.com"
# DEEPSEEK_MODEL = "deepseek-v4-flash"
EOF
  echo "Edit secrets: nano $APP_DIR/.streamlit/secrets.toml"
fi

cat > /etc/systemd/system/hsi-streamlit.service <<EOF
[Unit]
Description=HSI Options Streamlit Dashboard
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$APP_DIR
Environment=PATH=$APP_DIR/.venv/bin:/usr/bin
ExecStart=$APP_DIR/.venv/bin/streamlit run app.py --server.port=$PORT --server.address=0.0.0.0 --server.headless=true
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable hsi-streamlit
systemctl restart hsi-streamlit
systemctl --no-pager status hsi-streamlit || true

echo "Done. Open http://<ECS公網IP>:$PORT (remember security group firewall)."