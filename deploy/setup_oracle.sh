#!/usr/bin/env bash
# One-shot setup for FPL Edge on an Oracle Cloud "Always Free" Ubuntu VM (ARM or x86).
#
#   sudo bash setup_oracle.sh <your-name>.duckdns.org
#
# Installs Python + the app as a systemd service (auto-start, auto-restart), and Caddy as an HTTPS
# reverse proxy (free Let's Encrypt certificate, renewed automatically). Re-running it updates the app.
set -euo pipefail

DOMAIN="${1:?usage: sudo bash setup_oracle.sh <your-name>.duckdns.org}"
APP_DIR=/opt/fpledge
DATA_DIR=/var/lib/fpledge
ENV_FILE=/etc/fpledge.env
BUNDLE="$(dirname "$(readlink -f "$0")")/../"

echo "==> Installing system packages"
apt-get update -y
apt-get install -y python3 python3-venv python3-pip debian-keyring debian-archive-keyring apt-transport-https curl rsync

echo "==> Opening ports 80/443 in the VM firewall (Oracle Ubuntu images block them by default)"
if ! iptables -C INPUT -p tcp --dport 80 -j ACCEPT 2>/dev/null; then
  iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
  iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
  netfilter-persistent save 2>/dev/null || (apt-get install -y iptables-persistent && netfilter-persistent save)
fi

echo "==> Copying the app to $APP_DIR"
id fpledge >/dev/null 2>&1 || useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin fpledge
mkdir -p "$APP_DIR" "$DATA_DIR"
# (config.json, if present, holds the owner's pre-login settings; it's moved into their account on first sign-in)
rsync -a --delete --exclude .venv --exclude cache --exclude userdata --exclude users.json --exclude secret.key \
      --exclude '__pycache__' --exclude deploy "$BUNDLE" "$APP_DIR/"
chown -R fpledge:fpledge "$DATA_DIR"

echo "==> Python environment"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip -q
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt" -q

echo "==> Settings file $ENV_FILE"
if [ ! -f "$ENV_FILE" ]; then
  cat > "$ENV_FILE" <<EOF
DATA_DIR=$DATA_DIR
PORT=8080
HOST=127.0.0.1
SECURE_COOKIES=1
BASE_URL=https://$DOMAIN
SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
# Invite list (comma-separated). Leave commented to use the default list in fpl/auth.py.
#ALLOWED_EMAILS=you@example.com,friend@example.com
# Forgot-password emails via Gmail: needs a Google "app password" (Google account > Security > App passwords)
#SMTP_HOST=smtp.gmail.com
#SMTP_PORT=587
#SMTP_USER=you@gmail.com
#SMTP_PASS=xxxx xxxx xxxx xxxx
EOF
  chmod 600 "$ENV_FILE"
fi

echo "==> systemd service"
cat > /etc/systemd/system/fpledge.service <<EOF
[Unit]
Description=FPL Edge
After=network-online.target
Wants=network-online.target

[Service]
User=fpledge
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/.venv/bin/python app.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
chown -R fpledge:fpledge "$APP_DIR"
systemctl daemon-reload
systemctl enable --now fpledge
systemctl restart fpledge

echo "==> Caddy (HTTPS)"
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y && apt-get install -y caddy
fi
cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
    encode gzip
    reverse_proxy 127.0.0.1:8080 {
        transport http {
            read_timeout 10m
        }
    }
}
EOF
systemctl reload caddy || systemctl restart caddy

echo "==> Checking the FPL API is reachable from this server"
curl -s -o /dev/null -w "FPL API HTTP %{http_code}\n" https://fantasy.premierleague.com/api/bootstrap-static/ || true

echo
echo "Done. Open https://$DOMAIN  (first load downloads all data, ~2 minutes)."
echo "Logs:     sudo journalctl -u fpledge -f"
echo "Settings: sudo nano $ENV_FILE  then  sudo systemctl restart fpledge"
