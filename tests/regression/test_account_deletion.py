"""Regression tests for deleting accounts without affecting other accounts."""
from pathlib import Path
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app.db.database import Base, Account, Transaction
from app.db import models as wallet_models
from app.db.models import AccountDetails, Deposit, Holding, ManualSnapshot, ImportBatch, ImportRow, MovementLink
from app.schemas import AccountDeletionConfirmation, AccountInput
from app.routes.accounts import account_deletion_preview, create_account, remove_account


def test_delete_account_and_its_data_preserves_other_accounts():
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
    from sqlalchemy import event
    @event.listens_for(engine,"connect")
    def fk_on(conn,_):
        conn.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        a=create_account(AccountInput(name="ING prova",provider="ING"),user={},db=db)
        b=create_account(AccountInput(name="Altro conto",provider="BBVA"),user={},db=db)
        aid,bid=a["account_id"],b["account_id"]
        from datetime import date
        tx1=Transaction(account_id=aid,provider="ING",date=date(2026,10,15),amount_minor=100,
                        currency="EUR",description="test",fingerprint="a"*64,source_details="{}")
        tx2=Transaction(account_id=bid,provider="BBVA",date=date(2026,10,15),amount_minor=-100,
                        currency="EUR",description="test",fingerprint="b"*64,source_details="{}")
        db.add_all([tx1,tx2]);db.flush()
        tx2.linked_transaction_id=tx1.id
        db.add(MovementLink(left_tx_id=tx1.id,right_tx_id=tx2.id,kind="transfer"))
        db.add(ManualSnapshot(account_id=aid,value_type="account_total",amount_minor=100,
                              as_of=date(2026,10,15),label="Test",applied_to_balance=True))
        db.add(ImportBatch(account_id=aid,filename="test.csv",file_sha256="c"*64,status="preview"))
        db.commit()
        impact=account_deletion_preview(aid,user={},db=db)
        assert impact["transactions"]==1 and impact["imports"]==1
        with pytest.raises(HTTPException) as error:
            remove_account(aid,AccountDeletionConfirmation(confirm_name="wrong"),user={},db=db)
        assert error.value.status_code==422
        assert db.get(Account,aid) is not None
        assert remove_account(aid,AccountDeletionConfirmation(confirm_name="ING prova"),user={},db=db)["ok"]
        db.expire_all()
        assert db.get(Account,aid) is None
        assert db.get(Account,bid) is not None
        assert db.get(Transaction,tx2.id).linked_transaction_id is None
        assert db.scalar(select(func.count()).select_from(MovementLink))==0
        assert db.scalar(select(func.count()).select_from(ImportBatch))==0
        assert db.scalar(select(func.count()).select_from(ManualSnapshot))==0


def test_settings_html_concatenation_and_delete_controls():
    js=(Path(__file__).resolve().parents[2]/"app/static/app.js").read_text(encoding="utf-8")
    section=js.split("async function renderSettings(){",1)[1].split("\nfunction ownerForm(",1)[0]
    assert "questions-setup-form" in section
    assert "delete-account-preview" in js
    assert 'case "account-delete-form":' in js
    # A trailing '+' followed by a leading '+' converts HTML to a number (NaN).
    for previous,current in zip(section.splitlines(),section.splitlines()[1:]):
        assert not (previous.rstrip().endswith("+") and current.lstrip().startswith("+"))
