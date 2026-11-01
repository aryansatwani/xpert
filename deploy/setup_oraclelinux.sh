#!/usr/bin/env bash
# One-shot setup for XPERT on an Oracle Cloud "Always Free" Oracle Linux 9 VM (ARM or x86).
#
#   sudo bash setup_oraclelinux.sh <your-name>.duckdns.org
#
# Installs Python 3.12 + the app as a systemd service (auto-start, auto-restart), and Caddy as an HTTPS
# reverse proxy (free Let's Encrypt certificate, renewed automatically). Re-running it updates the app.
set -euo pipefail

DOMAIN="${1:?usage: sudo bash setup_oraclelinux.sh <your-name>.duckdns.org}"
APP_DIR=/opt/fpledge
DATA_DIR=/var/lib/fpledge
ENV_FILE=/etc/fpledge.env
BUNDLE="$(dirname "$(readlink -f "$0")")/../"

echo "==> Installing system packages"
dnf install -y python3.12 python3.12-pip rsync unzip curl tar >/dev/null

echo "==> Opening ports 80/443 in the VM firewall"
firewall-cmd --permanent --add-service=http --add-service=https >/dev/null
firewall-cmd --reload >/dev/null

echo "==> Copying the app to $APP_DIR"
id fpledge >/dev/null 2>&1 || useradd --system --home-dir "$DATA_DIR" --shell /sbin/nologin fpledge
mkdir -p "$APP_DIR" "$DATA_DIR"
rsync -a --delete --exclude .venv --exclude cache --exclude userdata --exclude users.json --exclude secret.key \
      --exclude '__pycache__' --exclude deploy --exclude uefa --exclude track "$BUNDLE" "$APP_DIR/"
chown -R fpledge:fpledge "$DATA_DIR"

echo "==> Python environment (a few minutes the first time)"
[ -x "$APP_DIR/.venv/bin/python" ] || python3.12 -m venv "$APP_DIR/.venv"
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
SECRET_KEY=$(python3.12 -c 'import secrets; print(secrets.token_hex(32))')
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

echo "==> App service"
cat > /etc/systemd/system/fpledge.service <<EOF
[Unit]
Description=XPERT fantasy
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
systemctl enable fpledge >/dev/null 2>&1
systemctl restart fpledge

echo "==> Caddy (HTTPS)"
if [ ! -x /usr/local/bin/caddy ]; then
  case "$(uname -m)" in aarch64) ARCH=arm64 ;; x86_64) ARCH=amd64 ;; *) echo "unsupported arch"; exit 1 ;; esac
  curl -fsSL "https://caddyserver.com/api/download?os=linux&arch=$ARCH" -o /usr/local/bin/caddy
  chmod 755 /usr/local/bin/caddy
  restorecon -v /usr/local/bin/caddy >/dev/null 2>&1 || true
fi
id caddy >/dev/null 2>&1 || useradd --system --home-dir /var/lib/caddy --create-home --shell /sbin/nologin caddy
mkdir -p /etc/caddy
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
cat > /etc/systemd/system/caddy.service <<EOF
[Unit]
Description=Caddy web server
After=network-online.target
Wants=network-online.target

[Service]
User=caddy
Group=caddy
Environment=XDG_DATA_HOME=/var/lib/caddy XDG_CONFIG_HOME=/var/lib/caddy
ExecStart=/usr/local/bin/caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
ExecReload=/usr/local/bin/caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always

[Install]
WantedBy=multi-user.target
EOF
# SELinux: let the proxy talk to the app on 127.0.0.1:8080
setsebool -P httpd_can_network_connect 1 >/dev/null 2>&1 || true
systemctl daemon-reload
systemctl enable caddy >/dev/null 2>&1
systemctl restart caddy

echo
echo "Done. Open https://$DOMAIN  (first load downloads all data, a few minutes)."
echo "Logs:     sudo journalctl -u fpledge -f"
echo "Settings: sudo nano $ENV_FILE  then  sudo systemctl restart fpledge"
