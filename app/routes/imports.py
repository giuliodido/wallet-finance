"""HTTP endpoints: imports."""

import json
import logging
from hashlib import sha256

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.database import Transaction, get_db
from app.db.models import (
    AccountDetails,
    ImportBatch,
    ImportIdentity,
    ImportProfile,
    ImportRow,
    MovementLink,
    TransactionComment,
)
from app.schemas import BalanceRepairApproval, ConfirmInput, MappingInput
from app.security.auth import session_auth
from app.security.csv_safety import neutralize_rows
from app.security.uploads import read_upload
from app.services.import_flow import (
    _deletion_impact,
    approved_mapping,
    batch_view,
    bind_statement_identity,
    materialize_preview,
    profile_key,
    validate_statement_identity,
)
from app.services.ledger import require_account
from app.services.parsers import amex as wallet_amex
from app.services.parsers.money import StatementError
from app.services.parsers.paypal import normalize_paypal_export
from app.services.parsers.statement import (
    detect_document_identity,
    has_required,
    is_balance_summary,
    read_document,
)
from app.services.presentation import provider_is

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/api/imports/preview")
async def preview(
    account_id: str = Form(...),
    file: UploadFile = File(...),
    user=Depends(session_auth),
    db: Session = Depends(get_db),
):
    """Validate and parse an upload into a preview; nothing reaches the ledger."""
    account = require_account(db, account_id)
    blob, filename = await read_upload(file)
    evidence = detect_document_identity(blob, filename)
    if evidence:
        validate_statement_identity(db, account, evidence)
    digest = sha256(blob).hexdigest()
    previous = db.scalar(
        select(ImportBatch)
        .where(ImportBatch.account_id == account_id, ImportBatch.file_sha256 == digest)
        .order_by(ImportBatch.id.desc())
    )
    if previous:
        result = batch_view(previous, db)
        result["duplicate_upload"] = True
        result["warnings"] = list(
            dict.fromkeys(
                result["warnings"]
                + [
                    "Identico file già analizzato per questo conto: non è stata aggiunta un'altra copia allo storico."
                ]
            )
        )
        if previous.status == "confirmed":
            for row in result["rows"]:
                if row["status"] in {"imported", "duplicate", "new"}:
                    row["status"] = "duplicate"
            result["counts"] = dict(
                __import__("collections").Counter(row["status"] for row in result["rows"])
            )
            result["status"] = "already_imported"
        return result
    try:
        headers, rows, warnings = read_document(blob, filename)
    except StatementError as exc:
        raise HTTPException(422, str(exc))
    # Neutralised before persistence so no later export can carry a live formula.
    headers, rows = neutralize_rows(headers, rows)
    paypal_export = normalize_paypal_export(headers, rows) if filename.lower().endswith(".csv") else None
    if paypal_export:
        if not account.is_virtual or not provider_is(account.provider, "paypal"):
            raise HTTPException(422, "Questo file è un export PayPal: seleziona una fonte PayPal, non ING.")
        headers, rows, paypal_warnings = paypal_export
        warnings.extend(paypal_warnings)
    amex_export = (
        wallet_amex.normalize_amex_export(headers, rows) if filename.lower().endswith(".csv") else None
    )
    if amex_export:
        if db.get(AccountDetails, account.account_id).kind != "amex":
            raise HTTPException(
                422,
                "Questo file è un export American Express: seleziona il conto American Express (tipo «American Express · pagamenti»), non una banca.",
            )
        headers, rows, amex_warnings, amex_mapping = amex_export
        warnings.extend(amex_warnings)
    # This bank-branded workbook has no verifiable IBAN. Never silently
    # attribute its transactions to another provider's account.
    if any(w.startswith("BBVA Ultime transazioni:") for w in warnings) and not provider_is(
        account.provider, "bbva"
    ):
        raise HTTPException(
            422, "Il file è un report Ultime transazioni BBVA. Seleziona un conto BBVA prima di importarlo."
        )
    batch = ImportBatch(
        account_id=account_id,
        filename=filename,
        file_sha256=digest,
        headers_json=json.dumps(headers, ensure_ascii=False),
        raw_json=json.dumps(rows, ensure_ascii=False),
        warnings_json=json.dumps(warnings, ensure_ascii=False),
    )
    db.add(batch)
    db.flush()
    if evidence:
        db.add(
            ImportIdentity(
                batch_id=batch.id,
                issuer=evidence["issuer"],
                identifier_hash=evidence["identifier_hash"],
                last4=evidence["last4"],
            )
        )
    db.commit()
    mapping, reused = approved_mapping(db, account.provider, headers)
    if paypal_export:
        mapping = {
            "date": "Data",
            "description": "Nome commerciante",
            "amount": "Importo",
            "currency": "Valuta",
            "reference": "Riferimento PayPal",
            "status": "Stato",
        }
        reused = False
    if amex_export:
        mapping = dict(amex_mapping)
        reused = False
    materialize_preview(batch, db, mapping)
    result = batch_view(batch, db)
    result["mapping_profile_reused"] = reused
    return result


@router.put("/api/imports/{id}/mapping")
def remap(id: int, body: MappingInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Rebuild a preview with a user-supplied column mapping. Raises 404 or 409."""
    batch = db.get(ImportBatch, id)
    if not batch:
        raise HTTPException(404, "Importazione non trovata")
    if batch.status == "confirmed":
        raise HTTPException(409, "Importazione già confermata")
    mapping = {
        k: v
        for k, v in body.mapping.items()
        if k
        in {
            "date",
            "value_date",
            "description",
            "amount",
            "credit",
            "debit",
            "currency",
            "running_balance",
            "notes",
            "movement_type",
            "status",
            "reference",
        }
        and v
    }
    if not has_required(mapping):
        raise HTTPException(422, "Servono data, descrizione e importo oppure entrate/uscite")
    if any(v not in json.loads(batch.headers_json) for v in mapping.values()):
        raise HTTPException(422, "Una o più colonne non sono nel file")
    try:
        materialize_preview(batch, db, mapping)
    except StatementError as exc:
        raise HTTPException(422, str(exc))
    account = require_account(db, batch.account_id)
    key = profile_key(account.provider, json.loads(batch.headers_json))
    profile = db.get(ImportProfile, key)
    if profile:
        profile.mapping_json = json.dumps(mapping, ensure_ascii=False)
    else:
        db.add(
            ImportProfile(
                provider=key[0], header_signature=key[1], mapping_json=json.dumps(mapping, ensure_ascii=False)
            )
        )
    db.commit()
    return batch_view(batch, db)


@router.post("/api/imports/{id}/confirm")
def confirm(id: int, body: ConfirmInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Commit the accepted preview rows to the ledger. Raises 404 or 409."""
    batch = db.get(ImportBatch, id)
    if not batch:
        raise HTTPException(404, "Importazione non trovata")
    if batch.status not in {"preview", "confirmed"}:
        raise HTTPException(409, "Associa prima le colonne")
    account = require_account(db, batch.account_id)
    evidence = db.get(ImportIdentity, batch.id)
    if evidence:
        validate_statement_identity(
            db,
            account,
            {"issuer": evidence.issuer, "identifier_hash": evidence.identifier_hash, "last4": evidence.last4},
        )
    rows = list(db.scalars(select(ImportRow).where(ImportRow.batch_id == id)))
    if body.accepted_ids is None:
        selected = {r.id for r in rows if r.status == "new"}
    else:
        selected = set(body.accepted_ids)
        if any(not any(x.id == rid and x.status == "new" for x in rows) for rid in selected):
            raise HTTPException(422, "Selezione non valida: righe duplicate, ambigue o già importate")
    inserted = 0
    for row in rows:
        if row.id not in selected:
            continue
        tx = Transaction(
            account_id=account.account_id,
            provider=account.provider,
            date=row.date,
            amount_minor=row.amount_minor,
            currency=row.currency,
            description=row.description,
            fingerprint=row.fingerprint,
            source_details=row.raw_json,
            kind="investment"
            if db.get(AccountDetails, account.account_id).kind in {"brokerage", "crypto", "forex"}
            else "ordinary",
            excluded_from_spending=account.is_virtual
            or db.get(AccountDetails, account.account_id).kind in {"brokerage", "crypto", "forex"},
        )
        try:
            with db.begin_nested():
                db.add(tx)
                db.flush()
            inserted += 1
            row.transaction_id = tx.id
            row.status = "imported"
        except IntegrityError:
            row.status = "duplicate"
            row.issue = "Movimento presente nell'archivio (anche per importazioni concorrenti)"
    bind_statement_identity(db, batch, account)
    batch.status = "confirmed"
    db.commit()
    try:
        cards = wallet_amex.reconcile_cards(db)
    except Exception:
        db.rollback()
        cards = None
        logger.exception("card reconciliation failed")  # never let card matching break an import
    return {
        "cards": cards,
        "inserted": inserted,
        "duplicates": sum(r.status == "duplicate" for r in rows),
        "review": sum(r.status == "review" for r in rows),
        "ignored": sum(r.status == "ignored" for r in rows),
    }


@router.get("/api/imports")
def import_history(user=Depends(session_auth), db: Session = Depends(get_db)):
    """List past import batches."""
    return [
        {
            "id": b.id,
            "account_id": b.account_id,
            "filename": b.filename,
            "status": b.status,
            "created_at": b.created_at.isoformat(),
        }
        for b in db.scalars(select(ImportBatch).order_by(ImportBatch.id.desc()).limit(50))
    ]


@router.get("/api/maintenance/invalid-balance-rows")
def invalid_balance_rows(user=Depends(session_auth), db: Session = Depends(get_db)):
    """Legacy repair preview: only imported rows explicitly labelled opening/closing balance."""
    candidates = []
    for row, tx in db.execute(
        select(ImportRow, Transaction)
        .join(Transaction, ImportRow.transaction_id == Transaction.id)
        .where(ImportRow.status == "imported")
    ):
        if is_balance_summary(row.description) and is_balance_summary(tx.description):
            candidates.append(
                {
                    "transaction_id": tx.id,
                    "batch_id": row.batch_id,
                    "account_id": tx.account_id,
                    "date": tx.date.isoformat(),
                    "description": row.description,
                }
            )
    return {"count": len(candidates), "candidates": candidates}


@router.post("/api/maintenance/invalid-balance-rows")
def repair_balance_rows(
    body: BalanceRepairApproval, user=Depends(session_auth), db: Session = Depends(get_db)
):
    """Remove balance summary rows that were imported as transactions."""
    if not body.confirm:
        raise HTTPException(422, "Conferma esplicitamente la correzione")
    rows = list(
        db.execute(
            select(ImportRow, Transaction)
            .join(Transaction, ImportRow.transaction_id == Transaction.id)
            .where(ImportRow.status == "imported")
        )
    )
    candidates = [
        (row, tx)
        for row, tx in rows
        if is_balance_summary(row.description) and is_balance_summary(tx.description)
    ]
    blocked = []
    for row, tx in candidates:
        if tx.reconciliation_status == "edited_by_user":
            blocked.append(tx.id)
        if db.scalar(select(TransactionComment.id).where(TransactionComment.transaction_id == tx.id)):
            blocked.append(tx.id)
        if db.scalar(
            select(MovementLink.id).where(
                (MovementLink.left_tx_id == tx.id) | (MovementLink.right_tx_id == tx.id)
            )
        ):
            blocked.append(tx.id)
        if db.scalar(select(Transaction.id).where(Transaction.linked_transaction_id == tx.id)):
            blocked.append(tx.id)
    if blocked:
        raise HTTPException(
            409,
            "Alcune righe di saldo sono state modificate o collegate: intervento manuale sui movimenti "
            + str(sorted(set(blocked))),
        )
    for row, tx in candidates:
        row.transaction_id = None
        row.status = "ignored"
        row.issue = "Saldo informativo rimosso dalle transazioni (riparazione v3)"
        db.flush()
        db.delete(tx)
    db.commit()
    return {
        "corrected": len(candidates),
        "notes": "I saldi rimangono visibili nelle righe originali dell'importazione",
    }


@router.get("/api/imports/{id}/deletion-preview")
def deletion_preview(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Describe the effect of deleting an import batch."""
    batch = db.get(ImportBatch, id)
    if not batch:
        raise HTTPException(404, "Importazione non trovata")
    return _deletion_impact(batch, db)


@router.delete("/api/imports/{id}")
def remove_import(
    id: int,
    mode: str = "history",
    confirm: bool = False,
    user=Depends(session_auth),
    db: Session = Depends(get_db),
):
    """History-only delete keeps the ledger; undo removes unprotected unique transactions.
    When a later confirmed overlapping file carries the same transaction, provenance is
    moved to that other file instead of deleting an operation that it still supports.
    """
    batch = db.get(ImportBatch, id)
    if not batch:
        raise HTTPException(404, "Importazione non trovata")
    if mode not in {"history", "undo"}:
        raise HTTPException(422, "Modalità non valida: history oppure undo")
    if not confirm:
        raise HTTPException(422, "Richiesta esplicita confirm=true necessaria")
    counts = _deletion_impact(batch, db)
    if mode == "undo" and counts["protected_transactions"]:
        raise HTTPException(
            409,
            "Impossibile annullare: movimenti modificati, commentati o collegati. Elimina solo lo storico oppure scollega prima i movimenti.",
        )
    promoted = 0
    removed = 0
    rows = list(db.scalars(select(ImportRow).where(ImportRow.batch_id == id).order_by(ImportRow.id)))
    if mode == "undo":
        for row in rows:
            if row.status != "imported" or row.transaction_id is None:
                continue
            tx = db.get(Transaction, row.transaction_id)
            if tx is None:
                continue
            other = db.scalar(
                select(ImportRow)
                .join(ImportBatch, ImportBatch.id == ImportRow.batch_id)
                .where(
                    ImportRow.batch_id != id,
                    ImportRow.fingerprint == row.fingerprint,
                    ImportBatch.account_id == batch.account_id,
                    ImportBatch.status == "confirmed",
                    ImportRow.status == "duplicate",
                )
                .order_by(ImportRow.id)
            )
            if other:
                other.transaction_id = tx.id
                other.status = "imported"
                other.issue = "Provenienza conservata dopo eliminazione del file precedente"
                tx.source_details = other.raw_json
                promoted += 1
            else:
                row.transaction_id = None
                db.flush()
                wallet_amex.drop_cycles(db, [tx.id])
                db.delete(tx)
                db.flush()
                removed += 1
    db.execute(delete(ImportRow).where(ImportRow.batch_id == id))
    db.delete(batch)
    db.commit()
    return {
        "deleted_import_id": id,
        "mode": mode,
        "removed_transactions": removed,
        "retained_transactions_from_other_files": promoted,
        "ledger_unchanged": mode == "history",
    }


@router.get("/api/imports/{id}")
def import_detail(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Return one import batch with its rows. Raises 404."""
    b = db.get(ImportBatch, id)
    if not b:
        raise HTTPException(404, "Importazione non trovata")
    return batch_view(b, db)
