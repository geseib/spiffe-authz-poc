"""Sign a user into the web app through the IdP (headless) and print the session cookie.
  webapp_login.py dana  ->  session=...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.browser import Browser, idp_sign_in  # noqa: E402

base = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8080"
b = Browser()
st, h, _ = b.get(base + "/login")
back = idp_sign_in(b, h["location"], sys.argv[1])
st, h, _ = b.get(back)
cookie = b.cookies.get(base.split("//")[1], {}).get("session")
if st != 303 or not cookie:
    sys.exit(f"login failed ({st})")
print(f"session={cookie}")
