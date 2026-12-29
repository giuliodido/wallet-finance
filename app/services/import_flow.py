"""Two-phase statement import: preview, mapping, account binding."""

import json
from datetime import date as CalendarDate
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.database import Transaction
from app.db.models import (
    AccountDetails,
    AccountIdentifier,
    ImportBatch,
    ImportIdentity,
    ImportProfile,
    ImportRow,
    MovementLink,
    TransactionComment,
)
from app.services.ledger import require_account
from app.services.parsers.statement import (
    build_preview,
    has_required,
    is_balance_summary,
    norm,
    reconciliation,
    suggested,
)
from app.services.presentation import provider_is


def validate_statement_identity(db, account, identity):
    """Check that the statement belongs to the chosen account. Raises HTTPException."""
    if not identity:
        return {"detected": False, "verified": False, "label": None}
    if not provider_is(account.provider, identity["issuer"].casefold()):
        raise HTTPException(
            409,
            "Il documento identifica "
            + identity["issuer"]
            + " ma il conto selezionato appartiene a un altro istituto",
        )
    known = db.get(AccountIdentifier, (identity["issuer"], identity["identifier_hash"]))
    if known and known.account_id != account.account_id:
        existing = db.get(AccountDetails, known.account_id)
        raise HTTPException(
            409,
            "Questo estratto appartiene a un altro conto Wallet già verificato: "
            + (existing.name if existing else "conto diverso")
            + ". Seleziona il conto corretto.",
        )
    linked = db.scalar(select(AccountIdentifier).where(AccountIdentifier.account_id == account.account_id))
    if linked and linked.identifier_hash != identity["identifier_hash"]:
        raise HTTPException(
            409,
            "Il conto Wallet selezionato è già collegato a un identificativo bancario diverso (termina in "
            + linked.last4
            + "). Crea o seleziona il conto corretto.",
        )
    return {
        "detected": True,
        "verified": bool(known),
        "issuer": identity["issuer"],
        "last4": identity["last4"],
        "label": ("Conto verificato" if known else "Nuovo conto: verifica e conferma l'abbinamento"),
    }


def bind_statement_identity(db, batch, account):
    """Remember the statement identifier for the account on confirmation."""
    evidence = db.get(ImportIdentity, batch.id)
    if not evidence:
        return
    payload = {
        "issuer": evidence.issuer,
        "identifier_hash": evidence.identifier_hash,
        "last4": evidence.last4,
    }
    validate_statement_identity(db, account, payload)
    if not db.get(AccountIdentifier, (evidence.issuer, evidence.identifier_hash)):
        db.add(
            AccountIdentifier(
                issuer=evidence.issuer,
                identifier_hash=evidence.identifier_hash,
                account_id=account.account_id,
                last4=evidence.last4,
            )
        )
        db.flush()


def batch_view(batch, db):
    """Serialise an import batch with rows and balance reconciliation."""
    rows = list(
        db.scalars(select(ImportRow).where(ImportRow.batch_id == batch.id).order_by(ImportRow.row_index))
    )
    mapping = json.loads(batch.mapping_json)
    report = reconciliation(json.loads(batch.raw_json), mapping) if has_required(mapping) else None
    old_balance_rows = sum(1 for r in rows if r.status == "imported" and is_balance_summary(r.description))
    identity = db.get(ImportIdentity, batch.id)
    status = None
    if identity:
        account = require_account(db, batch.account_id)
        status = validate_statement_identity(
            db,
            account,
            {"issuer": identity.issuer, "identifier_hash": identity.identifier_hash, "last4": identity.last4},
        )
    return {
        "statement_account": status,
        "reconciliation": report,
        "legacy_balance_transactions": old_balance_rows,
        "id": batch.id,
        "account_id": batch.account_id,
        "filename": batch.filename,
        "status": batch.status,
        "created_at": batch.created_at.isoformat(),
        "headers": json.loads(batch.headers_json),
        "mapping": json.loads(batch.mapping_json),
        "warnings": json.loads(batch.warnings_json),
        "counts": dict(__import__("collections").Counter(r.status for r in rows)),
        "rows": [
            {
                "id": r.id,
                "row_index": r.row_index,
                "date": r.date.isoformat() if r.date else None,
                "amount_minor": r.amount_minor,
                "currency": r.currency,
                "description": r.description,
                "status": r.status,
                "issue": r.issue,
                "transaction_id": r.transaction_id,
                "raw": json.loads(r.raw_json),
            }
            for r in rows
        ],
    }


def materialize_preview(batch, db, mapping):
    """Parse the stored rows with a mapping and replace the preview rows."""
    rows = json.loads(batch.raw_json)
    account = require_account(db, batch.account_id)
    parsed, warnings = build_preview(rows, mapping, account, db)
    db.execute(delete(ImportRow).where(ImportRow.batch_id == batch.id))
    for row in parsed:
        row_data = {
            k: row.get(k)
            for k in ("date", "amount_minor", "currency", "description", "fingerprint", "status", "issue")
        }
        if row_data["date"]:
            row_data["date"] = CalendarDate.fromisoformat(row_data["date"])
        db.add(
            ImportRow(
                batch_id=batch.id,
                row_index=row["row_index"],
                raw_json=json.dumps(row["raw"], ensure_ascii=False),
                **row_data,
            )
        )
    batch.mapping_json = json.dumps(mapping)
    original = json.loads(batch.warnings_json)
    batch.warnings_json = json.dumps(list(dict.fromkeys(original + warnings)), ensure_ascii=False)
    batch.status = "preview" if has_required(mapping) else "needs_mapping"
    db.commit()


def schema_signature(headers: list[str]) -> str:
    """Return a stable hash of a header set."""
    canonical = "|".join(sorted(norm(h) for h in headers))
    return sha256(canonical.encode("utf-8")).hexdigest()


def profile_key(provider: str, headers: list[str]):
    """Return the key of a saved mapping profile."""
    return (provider.casefold().strip(), schema_signature(headers))


def approved_mapping(db: Session, provider: str, headers: list[str]):
    """Return the saved mapping for this layout, else a suggested one."""
    profile = db.get(ImportProfile, profile_key(provider, headers))
    if not profile:
        return suggested(headers), False
    columns = set(headers)
    mapping = json.loads(profile.mapping_json)
    if not has_required(mapping) or any(v not in columns for v in mapping.values()):
        return suggested(headers), False
    return mapping, True


def _deletion_impact(batch, db):
    rows = list(db.scalars(select(ImportRow).where(ImportRow.batch_id == batch.id)))
    imported = [r for r in rows if r.status == "imported" and r.transaction_id is not None]
    affected = 0
    protected = 0
    transferred = 0
    for row in imported:
        tx = db.get(Transaction, row.transaction_id)
        if tx is None:
            continue
        linked = db.scalar(
            select(MovementLink.id).where(
                (MovementLink.left_tx_id == tx.id) | (MovementLink.right_tx_id == tx.id)
            )
        )
        edited = tx.reconciliation_status == "edited_by_user" or bool(tx.note)
        annotated = bool(
            db.scalar(select(TransactionComment.id).where(TransactionComment.transaction_id == tx.id))
        )
        referred = bool(db.scalar(select(Transaction.id).where(Transaction.linked_transaction_id == tx.id)))
        if linked or edited or annotated or referred:
            protected += 1
            continue
        alternatives = list(
            db.scalars(
                select(ImportRow)
                .join(ImportBatch, ImportBatch.id == ImportRow.batch_id)
                .where(
                    ImportRow.batch_id != batch.id,
                    ImportRow.fingerprint == row.fingerprint,
                    ImportBatch.account_id == batch.account_id,
                    ImportBatch.status == "confirmed",
                    ImportRow.status == "duplicate",
                )
            )
        )
        if alternatives:
            transferred += 1
        else:
            affected += 1
    return {
        "imported_count": len(imported),
        "would_remove_transactions": affected,
        "would_keep_by_other_file": transferred,
        "protected_transactions": protected,
        "file_rows": len(rows),
    }
