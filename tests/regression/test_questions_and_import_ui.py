"""Security questions and import UI regressions, with an isolated in-memory DB."""
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app.db.database import Base
from app.db import models as wallet_models
from app.security.credentials import configure_questions, verify_questions

def test_questions_hash_and_verify():
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        configure_questions(db,"Prima domanda privata?","Risposta privata alfa","Seconda domanda privata?","Risposta privata beta")
        assert verify_questions(db," risposta PRIVATA alfa ","Risposta privata beta")
        assert not verify_questions(db,"sbagliata","Risposta privata beta")
        record=db.get(wallet_models.SecurityQuestions,1)
        assert "Risposta privata alfa" not in record.answer_one_hash
        assert record.question_one=="Prima domanda privata?"

def test_import_controls_and_recovery_ui_present():
    root=Path(__file__).resolve().parents[2]
    js=(root/"app/static/app.js").read_text(encoding="utf-8")
    html=(root/"app/static/index.html").read_text(encoding="utf-8")
    assert '<form id="import-form"' in js
    assert '"/imports/preview"' in js
    assert 'id="questions-setup-form"' in js
    assert 'id="question-recovery-form"' in html
