import base64
import hashlib
import hmac
import os
import secrets
import time

import jwt

SECRET = os.getenv("JWT_SECRET") or secrets.token_urlsafe(48)  # per-process in dev
TTL = 60 * 60 * 24 * 60


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "s1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, s, h = stored.split("$")
        salt, want = base64.b64decode(s), base64.b64decode(h)
        got = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got, want)
    except Exception:
        return False


def make_token(uid: int) -> str:
    return jwt.encode({"sub": str(uid), "exp": int(time.time()) + TTL}, SECRET, algorithm="HS256")


def read_token(tok: str) -> int | None:
    try:
        return int(jwt.decode(tok, SECRET, algorithms=["HS256"])["sub"])
    except Exception:
        return None


class RateLimit:
    """Tiny in-memory limiter (per process). Good enough for one small instance."""

    def __init__(self, n: int, per: int):
        self.n, self.per, self.hits = n, per, {}

    def ok(self, key: str) -> bool:
        t = time.time()
        q = [x for x in self.hits.get(key, []) if t - x < self.per]
        if len(q) >= self.n:
            self.hits[key] = q
            return False
        q.append(t)
        self.hits[key] = q
        return True
