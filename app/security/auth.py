"""Server-side sessions and CSRF verification.

The cookie holds a random token; the database holds only its SHA-256. Logout and
password changes therefore revoke access, which a signed stateless cookie cannot do.
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app import config
from app.db.database import get_db
from app.db.models import AuthSession
from app.security.credentials import credentials

COOKIE = "wallet_session"
CSRF_HEADER = "X-Wallet-CSRF"
SESSION_SECONDS = 8 * 3600
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def start_session(db: Session, response: Response, version: int, previous: str | None = None) -> dict:
    """Open a server-side session, set the cookie and return the CSRF token."""
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    db.execute(delete(AuthSession).where(AuthSession.expires_at < _now()))
    if previous:
        # Session fixation: whatever token the client presented stops being valid at login.
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _digest(previous)))
    db.add(
        AuthSession(
            token_hash=_digest(token),
            csrf=csrf,
            version=version,
            expires_at=_now() + timedelta(seconds=SESSION_SECONDS),
        )
    )
    db.commit()
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_SECONDS,
        path="/",
        httponly=True,
        samesite="strict",
        secure=config.cookie_secure(),
    )
    return {"csrf": csrf, "expires_hours": SESSION_SECONDS // 3600}


def end_session(db: Session, request: Request, response: Response) -> None:
    """Revoke the current session and clear the cookie."""
    db.execute(delete(AuthSession).where(AuthSession.token_hash == _digest(request.cookies.get(COOKIE, ""))))
    db.commit()
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict", secure=config.cookie_secure())


def session_auth(request: Request, db: Session = Depends(get_db)) -> dict:
    """Authenticate the request cookie and CSRF token. Raises 401 or 403."""
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Not authenticated")
    record = db.get(AuthSession, _digest(token))
    credential = credentials(db)
    if (
        not record
        or not credential
        or record.expires_at < _now()
        or record.version != credential.session_version
    ):
        raise HTTPException(401, "Session expired")
    if request.method not in SAFE_METHODS:
        supplied = request.headers.get(CSRF_HEADER, "")
        if not secrets.compare_digest(supplied.encode(), record.csrf.encode()):
            raise HTTPException(403, "CSRF token required")
    return {"csrf": record.csrf}
