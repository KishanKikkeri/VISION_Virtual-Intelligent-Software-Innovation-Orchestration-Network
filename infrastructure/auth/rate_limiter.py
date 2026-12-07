"""
infrastructure/auth/rate_limiter.py
===================================
M5.2 — Sliding-window rate limiter & brute-force lockout for auth endpoints.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Deque, Dict

from fastapi import HTTPException, status


class AuthRateLimiter:
    """Tracks failed authentication attempts per key (e.g. email or IP)."""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: float = 300.0,
        lockout_seconds: float = 300.0,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lockout_seconds = lockout_seconds
        self._failures: Dict[str, Deque[float]] = defaultdict(deque)
        self._locked_until: Dict[str, float] = {}

    def _prune(self, key: str, now: float) -> None:
        dq = self._failures[key]
        cutoff = now - self.window_seconds
        while dq and dq[0] < cutoff:
            dq.popleft()

    def check_allowed(self, key: str, *, now: float | None = None) -> None:
        ts = now if now is not None else time.monotonic()
        locked_until = self._locked_until.get(key)
        if locked_until is not None:
            if ts < locked_until:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many failed login attempts. Try again later.",
                )
            del self._locked_until[key]
            self._failures.pop(key, None)

    def record_failure(self, key: str, *, now: float | None = None) -> bool:
        """Record a failed attempt. Returns True if the key is now locked out."""
        ts = now if now is not None else time.monotonic()
        self._prune(key, ts)
        self._failures[key].append(ts)
        if len(self._failures[key]) >= self.max_attempts:
            self._locked_until[key] = ts + self.lockout_seconds
            return True
        return False

    def record_success(self, key: str) -> None:
        self._failures.pop(key, None)
        self._locked_until.pop(key, None)


default_rate_limiter = AuthRateLimiter()

