"""Credential lifecycle. Every change bumps session_version, which revokes all sessions."""

import hmac
import json
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.db.models import SecurityQuestions, WalletCredential
from app.security.passwords import (
    hash_secret,
    new_recovery_codes,
    recovery_digest,
    validate_password,
    verify_secret,
)


def credentials(db: Session) -> WalletCredential | None:
    """Return the single stored credential, or None."""
    return db.get(WalletCredential, 1)


def verify_login(db: Session, password: str) -> bool:
    """Check a password against the stored hash."""
    credential = credentials(db)
    return bool(credential) and verify_secret(password, credential.password_hash)


def update_password(db: Session, new_password: str) -> dict:
    """Store a new password, revoke sessions and return recovery codes. Raises ValueError."""
    validate_password(new_password)
    hashed = hash_secret(new_password)
    codes, digests = new_recovery_codes()
    credential = credentials(db)
    if credential is None:
        credential = WalletCredential(id=1, session_version=0)
        db.add(credential)
    credential.password_hash = hashed
    credential.recovery_hashes_json = json.dumps(digests)
    credential.session_version += 1
    credential.changed_at = datetime.now(timezone.utc)
    db.commit()
    return {"recovery_codes": codes, "session_version": credential.session_version}


def regenerate_recovery(db: Session) -> dict:
    """Issue new recovery codes and revoke sessions. Raises ValueError."""
    credential = credentials(db)
    if not credential:
        raise ValueError("Configura prima una password personale")
    codes, digests = new_recovery_codes()
    credential.recovery_hashes_json = json.dumps(digests)
    credential.session_version += 1
    credential.changed_at = datetime.now(timezone.utc)
    db.commit()
    return {"recovery_codes": codes, "session_version": credential.session_version}


def redeem_recovery(db: Session, code: str, new_password: str) -> dict | None:
    """Reset the password with a recovery code; None if the code is invalid."""
    credential = credentials(db)
    if not credential or len(code) > 100:
        return None
    check = recovery_digest(code)
    if not any(hmac.compare_digest(check, stored) for stored in json.loads(credential.recovery_hashes_json)):
        return None
    return update_password(db, new_password)


def _normalize_answer(answer: str) -> str:
    value = " ".join(answer.strip().casefold().split())
    if not 4 <= len(value) <= 200:
        raise ValueError("Ogni risposta deve avere tra 4 e 200 caratteri")
    return value


def configure_questions(db: Session, q1: str, a1: str, q2: str, a2: str) -> None:
    """Store recovery questions and hashed answers. Raises ValueError if too weak."""
    q1, q2 = q1.strip(), q2.strip()
    if not 8 <= len(q1) <= 200 or not 8 <= len(q2) <= 200 or q1.casefold() == q2.casefold():
        raise ValueError("Scegli due domande diverse di almeno 8 caratteri")
    a1, a2 = _normalize_answer(a1), _normalize_answer(a2)
    if a1 == a2:
        raise ValueError("Le risposte devono essere diverse")
    record = db.get(SecurityQuestions, 1)
    if record is None:
        record = SecurityQuestions(id=1)
        db.add(record)
    record.question_one, record.question_two = q1, q2
    record.answer_one_hash, record.answer_two_hash = hash_secret(a1), hash_secret(a2)
    db.commit()


def verify_questions(db: Session, a1: str, a2: str) -> bool:
    """Check both recovery answers."""
    record = db.get(SecurityQuestions, 1)
    if record is None:
        return False
    try:
        a1, a2 = _normalize_answer(a1), _normalize_answer(a2)
    except ValueError:
        return False
    # Both hashes are always evaluated so timing does not reveal which answer was wrong.
    first = verify_secret(a1, record.answer_one_hash)
    second = verify_secret(a2, record.answer_two_hash)
    return first and second
