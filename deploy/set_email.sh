#!/usr/bin/env bash
# Turn on "forgot password" emails (Gmail).  Run on the server:  sudo xpert-set-email
# Asks for your Gmail address and a Google *app password* (typed invisibly), stores them only in
# /etc/fpledge.env (readable by root only), restarts the app and sends you a test email.
set -euo pipefail
ENV_FILE=/etc/fpledge.env

read -rp "Gmail address to send from: " GMAIL
read -rsp "Google app password (16 letters, input hidden): " APPPW; echo
APPPW="${APPPW// /}"   # Google shows it in groups of 4; spaces don't matter
[ -n "$GMAIL" ] && [ ${#APPPW} -ge 16 ] || { echo "That doesn't look right: nothing was changed."; exit 1; }

# drop any previous mail settings, then add the new ones
grep -vE '^#?SMTP_(HOST|PORT|USER|PASS|FROM)=' "$ENV_FILE" > "$ENV_FILE.new" || true
cat >> "$ENV_FILE.new" <<EOF
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=$GMAIL
SMTP_PASS=$APPPW
SMTP_FROM=XPERT <$GMAIL>
EOF
chmod 600 "$ENV_FILE.new"
mv "$ENV_FILE.new" "$ENV_FILE"
systemctl restart fpledge

echo "Sending a test email to $GMAIL ..."
cd /opt/fpledge
if sudo -u fpledge env $(grep -E '^SMTP_' "$ENV_FILE" | sed 's/^SMTP_FROM=.*//' | xargs) SMTP_FROM="XPERT <$GMAIL>" \
     .venv/bin/python -c "from fpl import auth; import sys; sys.exit(0 if auth.send_mail('$GMAIL', 'XPERT email is working', 'Forgot-password emails are now switched on for XPERT.') else 1)"; then
  echo "Done: check your inbox. Forgot-password emails are on."
else
  echo "Gmail refused it (see the [mail] line above). Check the address and app password, then run: sudo xpert-set-email"
fi
