"""HTTP endpoints: authentication and account recovery."""

import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import config
from app.db.database import get_db
from app.db.models import SecurityQuestions
from app.security import credentials as store
from app.security import ratelimit
from app.security.auth import COOKIE, end_session, session_auth, start_session

router = APIRouter()


class Login(BaseModel):
    """Login request body."""
    password: str = Field(min_length=1, max_length=256)


class PasswordChange(BaseModel):
    """Password change request body."""
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class RecoveryInput(BaseModel):
    """Recovery code redemption body."""
    recovery_code: str = Field(min_length=12, max_length=100)
    new_password: str = Field(min_length=12, max_length=256)


class AuthCheck(BaseModel):
    """Re-authentication body for sensitive actions."""
    current_password: str = Field(min_length=1, max_length=256)


class QuestionsSetup(BaseModel):
    """Security question enrolment body."""
    current_password: str = Field(min_length=1, max_length=256)
    question_one: str = Field(min_length=8, max_length=200)
    answer_one: str = Field(min_length=4, max_length=200)
    question_two: str = Field(min_length=8, max_length=200)
    answer_two: str = Field(min_length=4, max_length=200)


class QuestionsRecovery(BaseModel):
    """Password recovery by questions body."""
    answer_one: str = Field(min_length=1, max_length=200)
    answer_two: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=12, max_length=256)


def require_current_password(db: Session, request: Request, password: str) -> None:
    """Re-authenticate with rate limiting. Raises 403 on a wrong password."""
    key = ratelimit.check("reauth", request, 6)
    if not store.verify_login(db, password):
        raise HTTPException(403, "Password attuale non valida")
    ratelimit.succeed(key)


def _require_questions_enabled() -> None:
    if not config.security_questions_enabled():
        raise HTTPException(403, "Recupero tramite domande disattivato su questo server")


@router.post("/api/auth/login")
def login(data: Login, request: Request, response: Response, db: Session = Depends(get_db)):
    """Verify the password and open a session. Raises 401 or 429."""
    key = ratelimit.check("login", request, 6)
    if not store.verify_login(db, data.password):
        raise HTTPException(401, "Password not valid")
    ratelimit.succeed(key)
    return start_session(db, response, store.credentials(db).session_version, request.cookies.get(COOKIE))


@router.get("/api/auth/session")
def current_session(user=Depends(session_auth)):
    """Return the CSRF token of the active session."""
    return {"csrf": user["csrf"], "authenticated": True}


@router.post("/api/auth/logout")
def logout(request: Request, response: Response, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Revoke the active session."""
    end_session(db, request, response)
    return {"ok": True}


@router.get("/api/auth/security")
def security_status(user=Depends(session_auth), db: Session = Depends(get_db)):
    """Report password state and remaining recovery codes."""
    current = store.credentials(db)
    return {
        "password_configured": True,
        "recovery_codes_remaining": len(json.loads(current.recovery_hashes_json)),
        "recovery_method": "offline-codes",
        "questions_enabled": config.security_questions_enabled(),
        "questions_configured": bool(db.get(SecurityQuestions, 1)),
        "session_hours": 8,
    }


def _rotated(db: Session, response: Response, result: dict) -> dict:
    result.update(start_session(db, response, result["session_version"]))
    return result


@router.post("/api/auth/password")
def set_personal_password(
    body: PasswordChange,
    request: Request,
    response: Response,
    user=Depends(session_auth),
    db: Session = Depends(get_db),
):
    """Change the password and return new recovery codes."""
    require_current_password(db, request, body.current_password)
    try:
        result = store.update_password(db, body.new_password)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    result["message"] = (
        "Password aggiornata. Conserva i nuovi codici di recupero: non verranno mostrati di nuovo."
    )
    return _rotated(db, response, result)


@router.post("/api/auth/recovery-codes")
def rotate_recovery_codes(
    body: AuthCheck,
    request: Request,
    response: Response,
    user=Depends(session_auth),
    db: Session = Depends(get_db),
):
    """Replace all recovery codes after re-authentication."""
    require_current_password(db, request, body.current_password)
    return _rotated(db, response, store.regenerate_recovery(db))


@router.post("/api/auth/recover")
def recover_password(
    body: RecoveryInput, request: Request, response: Response, db: Session = Depends(get_db)
):
    """Unauthenticated reset with one offline 128-bit code."""
    key = ratelimit.check("recover", request, 6)
    try:
        result = store.redeem_recovery(db, body.recovery_code, body.new_password)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if result is None:
        raise HTTPException(401, "Codice di recupero non valido")
    ratelimit.succeed(key)
    return _rotated(db, response, result)


@router.get("/api/auth/questions")
def get_recovery_questions(db: Session = Depends(get_db)):
    """Return the configured recovery questions when the feature is enabled."""
    record = db.get(SecurityQuestions, 1) if config.security_questions_enabled() else None
    return {
        "configured": bool(record),
        "question_one": record.question_one if record else None,
        "question_two": record.question_two if record else None,
    }


@router.post("/api/auth/questions")
def set_recovery_questions(
    body: QuestionsSetup,
    request: Request,
    user=Depends(session_auth),
    db: Session = Depends(get_db),
):
    """Store recovery questions after re-authentication."""
    _require_questions_enabled()
    require_current_password(db, request, body.current_password)
    try:
        store.configure_questions(db, body.question_one, body.answer_one, body.question_two, body.answer_two)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"ok": True}


@router.post("/api/auth/recover-questions")
def recover_with_questions(
    body: QuestionsRecovery, request: Request, response: Response, db: Session = Depends(get_db)
):
    """Reset the password from correct answers, with a stricter rate limit."""
    _require_questions_enabled()
    key = ratelimit.check("recover-questions", request, 5)
    if not store.verify_questions(db, body.answer_one, body.answer_two):
        raise HTTPException(401, "Risposte non valide")
    try:
        result = store.update_password(db, body.new_password)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    ratelimit.succeed(key)
    return _rotated(db, response, result)
