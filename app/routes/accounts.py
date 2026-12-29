"""HTTP endpoints: accounts."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.db.database import Account, Transaction, get_db
from app.db.models import (
    AccountDetails,
    AccountIdentifier,
    BulkEditItem,
    Deposit,
    Holding,
    ImportBatch,
    ImportIdentity,
    ImportRow,
    ManualSnapshot,
    MovementLink,
    Ownership,
    PaymentSourceLink,
    Person,
    TransactionComment,
    TransactionLabel,
)
from app.schemas import (
    AccountDeletionConfirmation,
    AccountInput,
    AccountPatch,
    FundingAccountInput,
    OwnersInput,
)
from app.security.auth import session_auth
from app.services.ledger import MODES, TYPES, account_view, require_account
from app.services.parsers import amex as wallet_amex

router = APIRouter()


@router.get("/api/accounts")
def accounts(user=Depends(session_auth), db: Session = Depends(get_db)):
    """List all accounts with their computed balances."""
    return [
        account_view(acc, d, db)
        for acc, d in db.execute(
            select(Account, AccountDetails)
            .join(AccountDetails, Account.account_id == AccountDetails.account_id)
            .order_by(AccountDetails.name)
        )
    ]


@router.post("/api/accounts")
def create_account(body: AccountInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Create an account. Raises 422 on invalid type, balance mode or values."""
    if body.kind not in TYPES or body.balance_mode not in MODES:
        raise HTTPException(422, "Invalid account kind/balance mode")
    if body.kind in {"paypal", "amex"} and (
        body.opening_balance_minor is not None or body.manual_balance_minor is not None
    ):
        raise HTTPException(422, "Le fonti di pagamento non hanno saldo patrimoniale")
    ident = "acc-" + uuid.uuid4().hex[:16]
    acc = Account(
        account_id=ident,
        provider=body.provider.strip(),
        currency=body.currency,
        is_virtual=body.kind in {"paypal", "amex"},
        opening_balance_minor=None if body.kind in {"paypal", "amex"} else body.opening_balance_minor,
    )
    d = AccountDetails(
        account_id=ident,
        name=body.name.strip(),
        kind=body.kind,
        group_name=body.group_name,
        note=body.note,
        included=False if body.kind in {"paypal", "amex"} else body.included,
        balance_mode=body.balance_mode,
        manual_balance_minor=body.manual_balance_minor,
    )
    db.add_all([acc, d])
    db.commit()
    return account_view(acc, d, db)


@router.patch("/api/accounts/{id}")
def edit_account(id: str, body: AccountPatch, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Update account details. Raises 404 or 422."""
    acc = require_account(db, id)
    d = db.get(AccountDetails, id)
    data = body.model_dump(exclude_unset=True)
    if "kind" in data and data["kind"] not in TYPES:
        raise HTTPException(422, "Invalid account kind")
    if "balance_mode" in data and data["balance_mode"] not in MODES:
        raise HTTPException(422, "Invalid balance mode")
    if acc.is_virtual and any(
        data.get(k) is not None for k in ("opening_balance_minor", "manual_balance_minor")
    ):
        raise HTTPException(422, "Le fonti di pagamento non hanno saldo patrimoniale")
    if "kind" in data and (data["kind"] in {"paypal", "amex"}) != acc.is_virtual:
        raise HTTPException(422, "Non è possibile trasformare un conto in una fonte di pagamento o viceversa")
    if "opening_balance_minor" in data:
        acc.opening_balance_minor = data.pop("opening_balance_minor")
    if acc.is_virtual:
        data["included"] = False  # payment methods are never part of net worth
    for k, v in data.items():
        setattr(d, k, v)
    d.updated_at = datetime.now(timezone.utc)
    db.commit()
    return account_view(acc, d, db)


@router.put("/api/accounts/{id}/funding")
def set_payment_funding(
    id: str, body: FundingAccountInput, user=Depends(session_auth), db: Session = Depends(get_db)
):
    """Set the bank account that funds a payment source. Raises 422 if not applicable."""
    source = require_account(db, id)
    if not source.is_virtual:
        raise HTTPException(422, "Il conto non è una fonte di pagamento")
    funding = db.get(Account, body.funding_account_id) if body.funding_account_id else None
    if body.funding_account_id and (not funding or funding.is_virtual or funding.account_id == id):
        raise HTTPException(422, "Seleziona un conto reale valido")
    db.execute(delete(PaymentSourceLink).where(PaymentSourceLink.source_account_id == id))
    if funding:
        db.add(PaymentSourceLink(source_account_id=id, funding_account_id=funding.account_id))
    db.commit()
    return {"ok": True}


@router.get("/api/accounts/{id}/deletion-preview")
def account_deletion_preview(id: str, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Count the records that deleting an account would remove."""
    acc = require_account(db, id)
    detail = db.get(AccountDetails, id)

    def count(model, condition):
        return int(db.scalar(select(func.count()).select_from(model).where(condition)) or 0)

    return {
        "account_id": id,
        "name": detail.name if detail else acc.provider,
        "transactions": count(Transaction, Transaction.account_id == id),
        "imports": count(ImportBatch, ImportBatch.account_id == id),
        "deposits": count(Deposit, Deposit.account_id == id),
        "holdings": count(Holding, Holding.account_id == id),
        "manual_values": count(ManualSnapshot, ManualSnapshot.account_id == id),
    }


@router.delete("/api/accounts/{id}")
def remove_account(
    id: str, body: AccountDeletionConfirmation, user=Depends(session_auth), db: Session = Depends(get_db)
):
    """Delete an account and its data after name and password confirmation."""
    acc = require_account(db, id)
    detail = db.get(AccountDetails, id)
    name = detail.name if detail else acc.provider
    if body.confirm_name.strip() != name:
        raise HTTPException(422, "Per eliminare il conto inserisci esattamente il suo nome")
    # Delete account-owned financial data atomically. Preserve other accounts'
    # transactions, breaking only cross-account references to removed rows.
    tx_ids = select(Transaction.id).where(Transaction.account_id == id)
    batch_ids = select(ImportBatch.id).where(ImportBatch.account_id == id)
    try:
        wallet_amex.drop_cycles(db, list(db.scalars(tx_ids)), card_account_id=id)
        db.execute(
            delete(MovementLink).where(
                (MovementLink.left_tx_id.in_(tx_ids)) | (MovementLink.right_tx_id.in_(tx_ids))
            )
        )
        db.execute(
            update(Transaction)
            .where(Transaction.linked_transaction_id.in_(tx_ids))
            .values(linked_transaction_id=None, reconciliation_status="unmatched")
        )
        db.execute(update(ImportRow).where(ImportRow.transaction_id.in_(tx_ids)).values(transaction_id=None))
        db.execute(delete(TransactionComment).where(TransactionComment.transaction_id.in_(tx_ids)))
        db.execute(delete(TransactionLabel).where(TransactionLabel.transaction_id.in_(tx_ids)))
        db.execute(delete(BulkEditItem).where(BulkEditItem.transaction_id.in_(tx_ids)))
        db.execute(delete(ImportRow).where(ImportRow.batch_id.in_(batch_ids)))
        db.execute(delete(ImportIdentity).where(ImportIdentity.batch_id.in_(batch_ids)))
        db.execute(delete(ImportBatch).where(ImportBatch.account_id == id))
        db.execute(delete(Transaction).where(Transaction.account_id == id))
        db.execute(delete(Deposit).where(Deposit.account_id == id))
        db.execute(delete(Holding).where(Holding.account_id == id))
        db.execute(delete(ManualSnapshot).where(ManualSnapshot.account_id == id))
        db.execute(
            delete(PaymentSourceLink).where(
                (PaymentSourceLink.source_account_id == id) | (PaymentSourceLink.funding_account_id == id)
            )
        )
        db.execute(delete(AccountIdentifier).where(AccountIdentifier.account_id == id))
        db.execute(delete(Ownership).where(Ownership.account_id == id))
        db.execute(delete(AccountDetails).where(AccountDetails.account_id == id))
        db.delete(acc)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"ok": True, "deleted_account_id": id}


@router.put("/api/accounts/{id}/owners")
def save_owners(id: str, body: OwnersInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Replace ownership shares. Raises 422 unless shares total 100."""
    require_account(db, id)
    if body.owners and (
        sum(x.share_percent for x in body.owners) != 100
        or len({x.person_id for x in body.owners}) != len(body.owners)
    ):
        raise HTTPException(
            422, "Le quote devono sommare esattamente 100% e ogni proprietario deve essere unico"
        )
    for x in body.owners:
        if not db.get(Person, x.person_id):
            raise HTTPException(422, f"Persona non presente: {x.person_id}")
    db.execute(delete(Ownership).where(Ownership.account_id == id))
    db.add_all(
        [Ownership(account_id=id, person_id=x.person_id, share_percent=x.share_percent) for x in body.owners]
    )
    db.commit()
    return {"ok": True}
