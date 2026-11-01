"""Connect your UEFA account (run on your own PC):

    python connect_uefa.py you@example.com

A normal Edge window opens at UCL Fantasy. Sign in to UEFA there, then open:
  1) Leagues -> one of your mini-leagues   2) the Leaderboard   3) click a rival to view their team
and close the window when done (or wait 10 minutes). The session (cookies) and the UEFA endpoints the site
used are saved to DATA_DIR/uefa/<your account>.json so XPERT can load your leagues and leaderboards.
Nothing is sent anywhere else. Your UEFA password is never seen or stored - only the session cookies.
"""
import hashlib
import json
import os
import sys
import time

from selenium import webdriver

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR", ROOT)
START = "https://gaming.uefa.com/en/uclfantasy/"
MAX_SECONDS = 600


def main():
    email = (sys.argv[1] if len(sys.argv) > 1 else "").strip().lower()
    if not email:
        sys.exit("usage: python connect_uefa.py you@example.com  (the email you sign in to XPERT with)")
    out_dir = os.path.join(DATA_DIR, "uefa")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, hashlib.sha256(email.encode()).hexdigest()[:16] + ".json")

    o = webdriver.EdgeOptions()
    o.add_argument("--window-size=1280,900")
    o.set_capability("ms:loggingPrefs", {"performance": "ALL"})
    d = webdriver.Edge(options=o)
    d.get(START)
    print("Sign in to UEFA in the window that opened, then visit Leagues, a league, the Leaderboard and a rival's team.")
    print("Close the window when you're done.")

    endpoints, headers, guid, cookies = {}, {}, None, []
    started = time.time()
    try:
        while time.time() - started < MAX_SECONDS:
            time.sleep(2)
            try:
                logs = d.get_log("performance")
                cookies = d.get_cookies()  # keep the latest, in case the window is closed next
            except Exception:
                break  # window closed
            for entry in logs:
                msg = json.loads(entry["message"])["message"]
                p = msg.get("params", {})
                if msg["method"] == "Network.requestWillBeSent":
                    url = p["request"]["url"]
                    if "/uclfantasy/services/api/" in url:
                        h = {k: v for k, v in p["request"].get("headers", {}).items() if k.lower() not in ("cookie",)}
                        headers.update({k: v for k, v in h.items() if k.lower() in ("authorization", "entity", "x-csrf-token", "token")})
                        if "/user/" in url and guid is None:
                            part = url.split("/user/", 1)[1].split("/", 1)[0]
                            if part and part != "undefined":
                                guid = part
                elif msg["method"] == "Network.responseReceived":
                    url = p["response"]["url"]
                    if "/uclfantasy/services/api/" in url and url not in endpoints:
                        body = None
                        try:
                            body = d.execute_cdp_cmd("Network.getResponseBody", {"requestId": p["requestId"]}).get("body")
                        except Exception:
                            pass
                        endpoints[url] = {"status": p["response"]["status"], "sample": (body or "")[:4000]}
                        print("  seen:", p["response"]["status"], url.split("/services/api/", 1)[1][:110])
    finally:
        try:
            cookies = d.get_cookies() or cookies
        except Exception:
            pass
        try:
            d.quit()
        except Exception:
            pass
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"email": email, "saved": time.time(), "guid": guid, "headers": headers,
                   "cookies": [{k: c.get(k) for k in ("name", "value", "domain", "path")} for c in cookies or []],
                   "endpoints": endpoints}, f, indent=1)
    print(f"Saved UEFA session for {email}: guid={guid}, {len(cookies or [])} cookies, {len(endpoints)} endpoints -> {out}")


if __name__ == "__main__":
    main()
