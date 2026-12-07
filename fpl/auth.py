"""Sign-in for a small invite-only group.

* Only emails on the allow-list can create an account or sign in (ALLOWED_EMAILS env var, else allowed_emails.txt).
* First visit: the person sets a username and password (hashed with werkzeug's PBKDF2; never stored in plain text).
* Each user gets their own settings file (team ID, mini-league, plans, experts).
* Repeated wrong passwords are throttled.
"""
import hashlib
import json
import os
import re
import secrets
import threading
import time

from werkzeug.security import check_password_hash, generate_password_hash

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("DATA_DIR", ROOT)
USERS_FILE = os.path.join(DATA_DIR, "users.json")
USERDATA_DIR = os.path.join(DATA_DIR, "userdata")
LEGACY_CONFIG = os.path.join(ROOT, "config.json")
OWNER = "aryansatwani@gmail.com"  # inherits the pre-login config.json on first sign-in

ALLOWED_FILE = os.path.join(ROOT, "allowed_emails.txt")  # one email per line; kept out of git
_lock = threading.Lock()
_attempts = {}
MAX_ATTEMPTS, WINDOW = 6, 10 * 60


def allowed_emails():
    """ALLOWED_EMAILS env var, else allowed_emails.txt, else just the owner."""
    env = os.environ.get("ALLOWED_EMAILS")
    if env:
        lst = env.split(",")
    elif os.path.exists(ALLOWED_FILE):
        with open(ALLOWED_FILE, encoding="utf-8") as f:
            lst = [line for line in f.read().splitlines() if not line.lstrip().startswith("#")]
    else:
        lst = [OWNER]
    return {e.strip().lower() for e in lst if e.strip()}


def is_admin(email):
    """Who can open the Users tab: the owner, plus anyone in ADMIN_EMAILS (comma-separated)."""
    admins = {OWNER} | {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()}
    return (email or "").lower() in admins


def accounts():
    """{email: {"username", "created"}} for every registered account (never the password hash)."""
    return {e: {"username": u["username"], "created": u.get("created")} for e, u in _load().items()}


def _load():
    if not os.path.exists(USERS_FILE):
        return {}
    with open(USERS_FILE, encoding="utf-8") as f:
        return json.load(f)


def _save(users):
    os.makedirs(os.path.dirname(USERS_FILE), exist_ok=True)
    tmp = USERS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(users, f, indent=2)
    os.replace(tmp, USERS_FILE)


def secret_key():
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    path = os.path.join(DATA_DIR, "secret.key")
    if not os.path.exists(path):
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


def throttled(key):
    now = time.time()
    hits = [t for t in _attempts.get(key, []) if now - t < WINDOW]
    _attempts[key] = hits
    return len(hits) >= MAX_ATTEMPTS


def _fail(key):
    _attempts.setdefault(key, []).append(time.time())


def status(email):
    email = (email or "").strip().lower()
    if email not in allowed_emails():
        return "not_allowed"
    return "registered" if email in _load() else "new"


def register(email, username, password, ip=""):
    email = (email or "").strip().lower()
    username = (username or "").strip()
    if email not in allowed_emails():
        return None, "This email isn't on the invite list."
    if not re.fullmatch(r"[\w .\-]{2,30}", username):
        return None, "Username must be 2–30 letters, numbers, spaces, dots or dashes."
    if len(password or "") < 8:
        return None, "Password must be at least 8 characters."
    with _lock:
        users = _load()
        if email in users:
            return None, "An account already exists for this email — sign in instead."
        users[email] = {"username": username, "pw": generate_password_hash(password), "created": time.time()}
        _save(users)
    return {"email": email, "username": username}, None


def login(email, password, ip=""):
    email = (email or "").strip().lower()
    key = f"{email}|{ip}"
    if throttled(key):
        return None, "Too many attempts — wait 10 minutes and try again."
    if email not in allowed_emails():
        _fail(key)
        return None, "This email isn't on the invite list."
    users = _load()
    u = users.get(email)
    if not u:
        return None, "No account yet for this email — use First-time setup."
    if not check_password_hash(u["pw"], password or ""):
        _fail(key)
        return None, "Wrong password."
    _attempts.pop(key, None)
    return {"email": email, "username": u["username"]}, None


# ------------------------------------------------------------------ forgotten password
RESET_MINUTES = 30


def _hash_token(t):
    return hashlib.sha256(t.encode()).hexdigest()


def start_reset(email, base_url, ip=""):
    """Create a one-time reset link (valid 30 min) and email it. Always answers the same way, so the
    page doesn't reveal which emails have accounts. Returns (sent_by_email, link_or_None)."""
    email = (email or "").strip().lower()
    key = f"reset|{ip}"
    if throttled(key):
        return False, None
    _fail(key)  # count every request towards the throttle
    with _lock:
        users = _load()
        if email not in users or email not in allowed_emails():
            return False, None
        token = secrets.token_urlsafe(32)
        users[email]["reset"] = {"hash": _hash_token(token), "exp": time.time() + RESET_MINUTES * 60}
        _save(users)
    link = f"{base_url.rstrip('/')}/login?reset={token}"
    name = users[email]["username"]
    text = (f"Hi {name},\n\nWe got a request to reset your XPERT password.\n\n"
            f"Please create a new password using this link (it works once, for the next {RESET_MINUTES} minutes):\n\n{link}\n\n"
            "If you didn't ask for this, ignore this email: your current password keeps working.\n\nXPERT")
    html = f"""<div style="font-family:Arial,Helvetica,sans-serif;max-width:480px;margin:auto;color:#1f0a22">
  <div style="background:#15151e;color:#fff;padding:18px 22px;border-radius:10px 10px 0 0;font-size:22px;font-weight:800;letter-spacing:.04em">XPERT</div>
  <div style="border:1px solid #e6dde8;border-top:0;padding:22px;border-radius:0 0 10px 10px">
    <p style="margin:0 0 12px">Hi {name},</p>
    <p style="margin:0 0 18px">We got a request to reset your XPERT password. Please create a new password:</p>
    <p style="margin:0 0 18px"><a href="{link}" style="background:#e10600;color:#fff;text-decoration:none;padding:12px 20px;border-radius:6px;font-weight:700;display:inline-block">Create a new password</a></p>
    <p style="margin:0 0 8px;font-size:13px;color:#76627a">The link works once, for the next {RESET_MINUTES} minutes. If the button doesn't work, copy this into your browser:<br><span style="word-break:break-all">{link}</span></p>
    <p style="margin:16px 0 0;font-size:13px;color:#76627a">Didn't ask for this? Ignore this email: your current password keeps working.</p>
  </div></div>"""
    sent = send_mail(email, "Create a new XPERT password", text, html)
    if not sent:  # no email service configured: the admin can pass the link on from the server log
        print(f"[password reset] {email}: {link}", flush=True)
    return sent, link


def finish_reset(token, password):
    if len(password or "") < 8:
        return None, "Password must be at least 8 characters."
    h = _hash_token(token or "")
    with _lock:
        users = _load()
        for email, u in users.items():
            r = u.get("reset")
            if r and secrets.compare_digest(r["hash"], h):
                if time.time() > r["exp"]:
                    return None, "This reset link has expired — request a new one."
                u["pw"] = generate_password_hash(password)
                u.pop("reset", None)
                _save(users)
                return {"email": email, "username": u["username"]}, None
    return None, "This reset link is invalid or has already been used."


def send_mail(to, subject, body, html=None):
    """Send via SMTP if configured (e.g. Gmail: SMTP_HOST=smtp.gmail.com, SMTP_PORT=587, SMTP_USER=you@gmail.com,
    SMTP_PASS=<Google app password>). Returns False when no mail service is set up."""
    host, user, pw = os.environ.get("SMTP_HOST"), os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
    if not (host and user and pw):
        return False
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_FROM") or f"XPERT <{user}>"
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", 587)), timeout=20) as s:
            s.starttls()
            s.login(user, pw)
            s.send_message(msg)
        return True
    except Exception as e:
        print(f"[mail] could not send to {to}: {e}", flush=True)
        return False


def set_password(email, password):
    """Admin reset (used by manage_users.py)."""
    email = email.strip().lower()
    with _lock:
        users = _load()
        if email not in users:
            return False
        users[email]["pw"] = generate_password_hash(password)
        _save(users)
    return True


def delete_user(email):
    with _lock:
        users = _load()
        if users.pop(email.strip().lower(), None) is None:
            return False
        _save(users)
    return True


def list_users():
    return {e: u["username"] for e, u in _load().items()}


def config_path(email):
    h = hashlib.sha256(email.strip().lower().encode()).hexdigest()[:16]
    return os.path.join(USERDATA_DIR, f"{h}.json")


def load_config(email):
    path = config_path(email)
    if not os.path.exists(path) and email.lower() == OWNER and os.path.exists(LEGACY_CONFIG):
        try:  # carry over the settings saved before sign-in existed
            with open(LEGACY_CONFIG, encoding="utf-8-sig") as f:
                save_config(email, json.load(f))
        except ValueError:
            pass
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except ValueError:
        return {}


def save_config(email, cfg):
    path = config_path(email)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, path)
