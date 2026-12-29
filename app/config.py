"""Environment configuration. Every optional feature that widens exposure is off by default."""

import os


def _flag(name: str) -> bool:
    return os.getenv(name, "0") == "1"


def allowed_hosts() -> set[str]:
    """Return the accepted Host header values: loopback names plus WALLET_ALLOWED_HOSTS."""
    extra = os.getenv("WALLET_ALLOWED_HOSTS", "")
    return {"localhost", "127.0.0.1", "::1"} | {h.strip().lower() for h in extra.split(",") if h.strip()}


def cookie_secure() -> bool:
    """Return True when session cookies must carry the Secure flag."""
    return _flag("WALLET_COOKIE_SECURE")


def security_questions_enabled() -> bool:
    """Return True when password recovery by questions is opted in."""
    return _flag("WALLET_ENABLE_SECURITY_QUESTIONS")


def web_lookup_enabled() -> bool:
    """Merchant lookup sends fragments of bank narratives to third parties."""
    return _flag("WALLET_ENABLE_WEB_LOOKUP")
