# Hosting FPL Edge on Oracle Cloud (Always Free)

You get an always-on server with 2 CPUs, 12 GB RAM and a 200 GB disk, free forever, at **https://\<name\>.duckdns.org**. Allow about 45 minutes the first time.

## 1. Create the Oracle account
1. Sign up at https://signup.cloud.oracle.com.
   - A card is needed for identity checks. Always Free resources are never charged.
   - Pick your **home region** carefully, because it can't be changed. Larger regions (Frankfurt, London, Ashburn) usually have ARM capacity. If you later see "Out of capacity", that region's free ARM machines are temporarily full.
2. Stay on the free tier. Don't click "Upgrade to Pay As You Go" unless you mean to.

## 2. Create the server
1. Go to Menu → **Compute → Instances → Create instance**.
2. **Image:** Canonical **Ubuntu 24.04**.
3. **Shape:** change it to **Ampere → VM.Standard.A1.Flex**, with **2 OCPUs and 12 GB memory**. The label should say "Always Free-eligible".
4. **Networking:** keep the defaults and make sure **Assign a public IPv4 address** is ticked.
5. **SSH keys:** choose "Generate a key pair for me" and **download the private key** (keep it safe).
6. Click **Create**. When it's running, copy the **Public IP address**.

## 3. Open the web ports in Oracle's firewall
1. On the instance page, click the **Subnet** link, then the **Default Security List**, then **Add Ingress Rules**.
2. Add a rule with source `0.0.0.0/0`, protocol TCP, destination port `80`.
3. Add another with source `0.0.0.0/0`, protocol TCP, destination port `443`.

## 4. Get a free web address
1. Go to https://www.duckdns.org and sign in with Google.
2. Create a subdomain, e.g. `fpledge`. This gives you `fpledge.duckdns.org`.
3. Paste the server's public IP into **current ip** and click **update ip**.

## 5. Upload and install (from this PC, in PowerShell)
```powershell
cd C:\Users\HP\fpl-recommender
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" deploy\make_bundle.py
scp -i C:\path\to\ssh-key.key fpledge.zip ubuntu@<PUBLIC_IP>:~
ssh -i C:\path\to\ssh-key.key ubuntu@<PUBLIC_IP>
```
Then, on the server:
```bash
sudo apt-get install -y unzip && unzip -o fpledge.zip -d fpledge && cd fpledge
sudo bash deploy/setup_oracle.sh fpledge.duckdns.org
```
Open **https://fpledge.duckdns.org**. Each of the five invited people creates their account on their first visit.

**Oracle Linux image instead of Ubuntu?** Log in as `opc` (not `ubuntu`) and run
`sudo bash deploy/setup_oraclelinux.sh <name>.duckdns.org` instead. (This is how xpert-fantasy.duckdns.org is set up.)

## 6. Turn on "forgot password" emails (optional, recommended)
1. In your Google account, go to Security → 2-Step Verification (it must be on) → **App passwords**, and create one called "FPL Edge".
2. On the server, run `sudo nano /etc/fpledge.env`. Uncomment the four `SMTP_` lines, fill in your Gmail address and the app password, then run `sudo systemctl restart fpledge`.

Until this is set up, reset links are written to the log. Run `sudo journalctl -u fpledge | grep "password reset"` and send the person the link.

## Updating the app later
Repeat step 5 with the new `fpledge.zip`. Accounts, plans and settings are kept in `/var/lib/fpledge`.

## Handy commands
| | |
|---|---|
| Live logs | `sudo journalctl -u fpledge -f` |
| Restart | `sudo systemctl restart fpledge` |
| List accounts | `cd /opt/fpledge && sudo -u fpledge env $(sudo cat /etc/fpledge.env \| xargs) .venv/bin/python manage_users.py list` |
| Reset a password | same, with `reset-password someone@example.com` |
| Change invite list | edit `ALLOWED_EMAILS` in `/etc/fpledge.env`, then restart |

If the last setup step prints `FPL API HTTP 403`, the FPL site is blocking that server's IP address. Tell me, and we'll route its requests a different way.
