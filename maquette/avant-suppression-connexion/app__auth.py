"""Mot de passe (scrypt, bibliothèque standard) et anti-bruteforce minimal."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque

N, R, P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, dklen=32)
    return f"scrypt:{N}:{R}:{P}:{salt.hex()}:{h.hex()}"  # sans « $ » : pas d'échappement dans .env


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, h = stored.replace("$", ":").split(":")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                              dklen=len(bytes.fromhex(h)))
        return hmac.compare_digest(calc.hex(), h)
    except (ValueError, TypeError):
        return False


class LoginLimiter:
    """5 échecs max par IP sur 15 minutes."""

    def __init__(self, max_fail: int = 5, window: int = 900):
        self.max_fail, self.window = max_fail, window
        self.fails: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, ip: str) -> deque[float]:
        q = self.fails[ip]
        while q and q[0] < time.time() - self.window:
            q.popleft()
        return q

    def blocked(self, ip: str) -> bool:
        return len(self._prune(ip)) >= self.max_fail

    def fail(self, ip: str) -> None:
        self._prune(ip).append(time.time())

    def reset(self, ip: str) -> None:
        self.fails.pop(ip, None)
