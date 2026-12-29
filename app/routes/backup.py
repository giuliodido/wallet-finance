"""HTTP endpoints: database backup."""

import os
import sqlite3
from tempfile import NamedTemporaryFile

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.db.database import engine, get_db
from app.routes.auth import AuthCheck, require_current_password
from app.security.auth import session_auth

router = APIRouter()


@router.post("/api/backup")
def backup(body: AuthCheck, request: Request, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Full data export: requires the password again, so a hijacked session is not enough."""
    require_current_password(db, request, body.current_password)
    tmp = NamedTemporaryFile(prefix="wallet-backup-", suffix=".sqlite3", delete=False)
    tmp.close()
    origin = engine.raw_connection()
    target = sqlite3.connect(tmp.name)
    try:
        origin.driver_connection.backup(target)
        target.execute("DELETE FROM auth_sessions")
        target.commit()
        target.execute("VACUUM")
    finally:
        origin.close()
        target.close()
    return FileResponse(
        tmp.name,
        media_type="application/octet-stream",
        filename="wallet-backup.sqlite3",
        background=BackgroundTask(os.unlink, tmp.name),
    )
