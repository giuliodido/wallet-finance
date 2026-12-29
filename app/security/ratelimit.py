"""In-memory sliding window for credential guessing. Single-process deployment only."""

import threading
import time

from fastapi import HTTPException, Request

WINDOW_SECONDS = 600
MAX_KEYS = 1024
_failures: dict[str, list[float]] = {}
_lock = threading.Lock()


def _key(bucket: str, request: Request) -> str:
    return f"{bucket}:{request.client.host if request.client else 'unknown'}"


def check(bucket: str, request: Request, limit: int) -> str:
    """Counts the attempt before verification, so parallel requests cannot exceed the limit."""
    key, now = _key(bucket, request), time.monotonic()
    with _lock:
        recent = [t for t in _failures.get(key, []) if now - t < WINDOW_SECONDS]
        if len(recent) >= limit:
            raise HTTPException(429, "Troppi tentativi; riprova tra 10 minuti")
        if len(_failures) >= MAX_KEYS and key not in _failures:
            # Evict only the stalest source: clearing everything would reset active lockouts.
            del _failures[min(_failures, key=lambda k: _failures[k][-1])]
        _failures[key] = recent + [now]
    return key


def succeed(key: str) -> None:
    """Clear the failure count after a successful attempt."""
    with _lock:
        _failures.pop(key, None)


def reset() -> None:
    """Clear all failure counts."""
    with _lock:
        _failures.clear()
