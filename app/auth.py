"""HR login: accounts come from an environment variable, passwords are stored as scrypt hashes,
and the login cookie is signed so it cannot be forged.

Make a hash:   python -m app.auth "the password"
Set on Render: ATS_USERS = hr1=<hash>;hr2=<hash>
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import time

_N, _R, _P = 2 ** 14, 8, 1
COOKIE_HOURS = 8
MAX_FAILS, FAIL_WINDOW = 5, 600


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, h = stored.split("$")
        if scheme != "scrypt":
            return False
        want = base64.b64decode(h)
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=_N, r=_R, p=_P, dklen=len(want))
        return hmac.compare_digest(got, want)
    except Exception:
        return False


def parse_users(raw: str) -> dict[str, str]:
    users = {}
    for part in raw.split(";"):
        if "=" in part:
            name, h = part.strip().split("=", 1)
            if name and h:
                users[name.strip().lower()] = h.strip()
    return users


OPEN_USER = "guest"


class Accounts:
    """With no accounts configured the app is open: no sign-in page, and each browser gets its own private
    workspace (a signed cookie). Setting ATS_USERS turns the sign-in back on."""

    def __init__(self, users: dict[str, str], secret: str | None = None):
        self.open = not users
        self.users = users or {OPEN_USER: "-"}
        self._secret = (secret or secrets.token_hex(32)).encode()
        self._fails: dict[str, list[float]] = {}
        self._dummy = hash_password("not-a-real-password")

    # --- login with throttling
    def _recent(self, key: str, now: float) -> list[float]:
        v = [t for t in self._fails.get(key, []) if now - t < FAIL_WINDOW]
        self._fails[key] = v
        return v

    def locked(self, key: str, now: float | None = None) -> bool:
        return len(self._recent(key, now or time.time())) >= MAX_FAILS

    def check(self, username: str, password: str, key: str, now: float | None = None) -> str | None:
        now = now or time.time()
        if self.locked(key, now):
            return None
        stored = self.users.get(username.strip().lower())
        ok = verify_password(password, stored or self._dummy) and stored is not None   # same work either way
        if not ok:
            self._fails[key].append(now)
            return None
        self._fails.pop(key, None)
        return username.strip().lower()

    # --- signed cookie
    def make_cookie(self, user: str, sid: str, now: float | None = None) -> str:
        body = base64.urlsafe_b64encode(json.dumps(
            {"u": user, "s": sid, "e": int((now or time.time()) + COOKIE_HOURS * 3600)}).encode()).decode()
        sig = hmac.new(self._secret, body.encode(), hashlib.sha256).hexdigest()
        return f"{body}.{sig}"

    def read_cookie(self, cookie: str | None, now: float | None = None) -> tuple[str, str] | None:
        try:
            body, sig = (cookie or "").rsplit(".", 1)
            want = hmac.new(self._secret, body.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, want):
                return None
            d = json.loads(base64.urlsafe_b64decode(body.encode()))
            if d["e"] < (now or time.time()) or d["u"] not in self.users:
                return None
            return d["u"], d["s"]
        except Exception:
            return None


def from_env() -> Accounts:
    users = parse_users(os.environ.get("ATS_USERS", ""))
    return Accounts(users, os.environ.get("ATS_SESSION_SECRET"))


if __name__ == "__main__":
    print(hash_password(sys.argv[1]) if len(sys.argv) > 1 else "usage: python -m app.auth PASSWORD")
