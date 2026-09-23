"""Bounded in-process login throttling for the single-process local platform."""
from __future__ import annotations

import math
import threading
import time
from collections import deque


class LoginRateLimiter:
    def __init__(
        self,
        *,
        account_limit: int = 5,
        ip_limit: int = 20,
        window_seconds: int = 15 * 60,
        max_keys: int = 10_000,
    ) -> None:
        self.account_limit = account_limit
        self.ip_limit = ip_limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _account_key(username: str) -> str:
        return f"account:{username.strip().casefold()}"

    @staticmethod
    def _ip_key(client_ip: str) -> str:
        return f"ip:{client_ip.strip() or 'unknown'}"

    def _prune(self, key: str, now: float) -> deque[float]:
        attempts = self._failures.setdefault(key, deque())
        cutoff = now - self.window_seconds
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if not attempts:
            self._failures.pop(key, None)
            return deque()
        return attempts

    def retry_after(self, username: str, client_ip: str, *, now: float | None = None) -> int:
        current = time.monotonic() if now is None else now
        with self._lock:
            retry = 0
            for key, limit in (
                (self._account_key(username), self.account_limit),
                (self._ip_key(client_ip), self.ip_limit),
            ):
                attempts = self._prune(key, current)
                if len(attempts) >= limit:
                    retry = max(retry, math.ceil(self.window_seconds - (current - attempts[0])))
            return max(0, retry)

    def record_failure(self, username: str, client_ip: str, *, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        with self._lock:
            for key in (self._account_key(username), self._ip_key(client_ip)):
                attempts = self._prune(key, current)
                if key not in self._failures:
                    self._failures[key] = attempts
                attempts.append(current)
            while len(self._failures) > self.max_keys:
                self._failures.pop(next(iter(self._failures)))

    def record_success(self, username: str) -> None:
        with self._lock:
            self._failures.pop(self._account_key(username), None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


login_rate_limiter = LoginRateLimiter()
