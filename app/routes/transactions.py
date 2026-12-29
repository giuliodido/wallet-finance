"""HTTP endpoints: transactions."""

import json
import uuid
from datetime import date as CalendarDate
from datetime import datetime, timezone
from hashlib import sha256

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config
from app.db.database import Account, Transaction, get_db
from app.db.models import (
    AccountDetails,
    BulkEditBatch,
    BulkEditItem,
    CategoryRule,
    MerchantNameRule,
    TransactionComment,
    TransactionLabel,
)
from app.schemas import (
    CategoryBulkApproval,
    CommentInput,
    ManualTx,
    SimilarInput,
    TransactionLabelInput,
    TxEdit,
)
from app.security.auth import session_auth
from app.security.csv_safety import neutralize_cell
from app.services import merchant_lookup as wallet_webid
from app.services.categories import CATEGORY_NAMES, merchant_key, normalize, short_description
from app.services.ledger import category_of, category_rules, genuine_transactions_clause, require_account
from app.services.matching import _bulk_category_candidates, _similar_candidates, _similar_view
from app.services.presentation import _with_cards, display_of, merchant_name_rules, paypal_enrichment, txview

router = APIRouter()


@router.get("/api/categories")
def available_categories(user=Depends(session_auth), db: Session = Depends(get_db)):
    """List built-in and custom categories."""
    return {
        "categories": list(CATEGORY_NAMES),
        "custom_categories": sorted(
            set(r.category for r in db.scalars(select(CategoryRule)) if r.category not in CATEGORY_NAMES)
        ),
        "learned_rules_count": db.scalar(select(func.count()).select_from(CategoryRule)),
    }


@router.get("/api/categories/auto-preview")
def preview_auto_categories(user=Depends(session_auth), db: Session = Depends(get_db)):
    """Show which transactions automatic classification would change."""
    candidates, unresolved = _bulk_category_candidates(db)
    counts = dict(__import__("collections").Counter(g["category"] for _, g in candidates))
    examples = [
        {
            "id": tx.id,
            "display_name": short_description(tx.description, tx.provider),
            "category": guess["category"],
            "source": guess["source"],
        }
        for tx, guess in candidates[:20]
    ]
    return {
        "eligible": len(candidates),
        "unresolved": unresolved,
        "by_category": counts,
        "examples": examples,
        "explanation": "Sono applicate solo regole ad alta confidenza o riconoscimenti confermati dall'utente; nessuna ricerca esterna dei dati bancari.",
    }


@router.post("/api/categories/auto-classify")
def apply_auto_categories(
    body: CategoryBulkApproval, user=Depends(session_auth), db: Session = Depends(get_db)
):
    """Apply automatic categories after explicit confirmation."""
    if not body.confirm:
        raise HTTPException(422, "Controlla prima l'anteprima e conferma la riclassificazione.")
    candidates, unresolved = _bulk_category_candidates(db)
    for tx, guess in candidates:
        tx.category = guess["category"]
    db.commit()
    return {"updated": len(candidates), "unresolved": unresolved}


@router.get("/api/transactions")
def transactions(
    account_id: str = "",
    q: str = "",
    category: str = "",
    date_from: CalendarDate | None = None,
    date_to: CalendarDate | None = None,
    direction: str = "all",
    kind: str = "",
    amount_min_minor: int | None = None,
    amount_max_minor: int | None = None,
    limit: int = 200,
    offset: int = 0,
    user=Depends(session_auth),
    db: Session = Depends(get_db),
):
    """Search transactions with filters and pagination. Raises 422 on invalid filters."""
    if not 1 <= limit <= 1000 or offset < 0:
        raise HTTPException(422, "Paginazione non valida")
    if date_from and date_to and date_to < date_from:
        raise HTTPException(422, "La data finale non può precedere quella iniziale")
    if direction not in {"all", "expense", "income"}:
        raise HTTPException(422, "Tipo operazione non valido")
    if kind and kind not in {"ordinary", "transfer", "investment", "ignore"}:
        raise HTTPException(422, "Tipologia movimento non valida")
    if amount_min_minor is not None and amount_min_minor < 0:
        raise HTTPException(422, "Importo minimo non valido")
    if amount_max_minor is not None and amount_max_minor < 0:
        raise HTTPException(422, "Importo massimo non valido")
    if amount_min_minor is not None and amount_max_minor is not None and amount_max_minor < amount_min_minor:
        raise HTTPException(422, "Importo massimo inferiore al minimo")
    if len(q) > 200 or len(category) > 100:
        raise HTTPException(422, "Filtro troppo lungo")
    base = select(Transaction).where(genuine_transactions_clause())
    if account_id:
        base = base.where(Transaction.account_id == account_id)
    if date_from:
        base = base.where(Transaction.date >= date_from)
    if date_to:
        base = base.where(Transaction.date <= date_to)
    if direction == "expense":
        base = base.where(Transaction.amount_minor < 0)
    if direction == "income":
        base = base.where(Transaction.amount_minor > 0)
    if kind:
        base = base.where(Transaction.kind == kind)
    if amount_min_minor is not None:
        base = base.where(func.abs(Transaction.amount_minor) >= amount_min_minor)
    if amount_max_minor is not None:
        base = base.where(func.abs(Transaction.amount_minor) <= amount_max_minor)
    found = list(db.scalars(base.order_by(Transaction.date.desc(), Transaction.id.desc())))
    learned = category_rules(db)
    enriched = paypal_enrichment(db, [tx.id for tx in found])
    display_rules = merchant_name_rules(db)
    for tx in found:
        enriched.setdefault(tx.id, {})["name_rules"] = display_rules
    for user_label in db.scalars(
        select(TransactionLabel).where(TransactionLabel.transaction_id.in_([tx.id for tx in found]))
    ):
        enriched.setdefault(user_label.transaction_id, {})["user_label"] = user_label.display_name
    lowered = normalize(q) if q.strip() else ""
    selected = []
    summaries = {}
    category_summary = {}
    amex_ids = {
        a.account_id
        for a, d in db.execute(
            select(Account, AccountDetails).join(
                AccountDetails, Account.account_id == AccountDetails.account_id
            )
        )
        if d.kind == "amex"
    }
    for tx in found:
        actual_cat = category_of(tx, learned)
        label = display_of(tx, enriched.get(tx.id))
        if category and actual_cat != category:
            continue
        # Card purchases stay out of the plain movements list (the bank debit is shown instead), but when a
        # category is being inspected they must be reachable: the charts count them, so the list must show them.
        counted_card = bool(category) and tx.kind == "ordinary" and not tx.excluded_from_spending
        hidden_card = tx.account_id in amex_ids and tx.account_id != account_id and not counted_card
        if hidden_card:
            # Card purchases never appear among the movements (the bank debit does); once reconciled
            # they still feed the per-category totals.
            if (
                not (
                    lowered
                    and lowered
                    not in normalize(
                        " ".join([tx.description, label, actual_cat, tx.note or "", tx.provider])
                    )
                )
                and tx.amount_minor < 0
                and tx.kind == "ordinary"
                and not tx.excluded_from_spending
            ):
                bucket = category_summary.setdefault(tx.currency, {})
                bucket[actual_cat] = bucket.get(actual_cat, 0) - tx.amount_minor
            continue
        if lowered and lowered not in normalize(
            " ".join([tx.description, label, actual_cat, tx.note or "", tx.provider])
        ):
            continue
        selected.append(tx)
        by = summaries.setdefault(tx.currency, {"income_minor": 0, "expenses_minor": 0, "net_minor": 0})
        by["net_minor"] += tx.amount_minor
        if tx.amount_minor > 0:
            by["income_minor"] += tx.amount_minor
        elif tx.amount_minor < 0:
            by["expenses_minor"] += -tx.amount_minor
            if tx.kind == "ordinary" and not tx.excluded_from_spending:
                bucket = category_summary.setdefault(tx.currency, {})
                bucket[actual_cat] = bucket.get(actual_cat, 0) - tx.amount_minor
    total = len(selected)
    page = selected[offset : offset + limit]
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "filters": {
            "account_id": account_id,
            "q": q,
            "category": category,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
            "direction": direction,
            "kind": kind,
        },
        "summary_by_currency": summaries,
        "expenses_by_category": category_summary,
        "rows": _with_cards(db, [txview(tx, enriched.get(tx.id), learned) for tx in page]),
    }


@router.get("/api/transactions/{id}")
def transaction_by_id(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Return one transaction with enrichment. Raises 404."""
    tx = db.get(Transaction, id)
    if not tx:
        raise HTTPException(404, "Transazione non trovata")
    enrichment = paypal_enrichment(db, [tx.id])
    enrichment.setdefault(tx.id, {})["name_rules"] = merchant_name_rules(db)
    label = db.get(TransactionLabel, tx.id)
    if label:
        enrichment.setdefault(tx.id, {})["user_label"] = label.display_name
    return txview(tx, enrichment.get(tx.id), category_rules(db))


@router.put("/api/transactions/{id}/display-name")
def update_transaction_display_name(
    id: int, body: TransactionLabelInput, user=Depends(session_auth), db: Session = Depends(get_db)
):
    """Set or clear the user label of a transaction."""
    tx = db.get(Transaction, id)
    if not tx:
        raise HTTPException(404, "Transazione non trovata")
    cleaned = neutralize_cell(" ".join(body.display_name.split()).strip())
    if cleaned:
        item = db.get(TransactionLabel, id)
        if item:
            item.display_name = cleaned
        else:
            db.add(TransactionLabel(transaction_id=id, display_name=cleaned))
    else:
        item = db.get(TransactionLabel, id)
        if item:
            db.delete(item)
    db.commit()
    return {
        "id": id,
        "display_name": cleaned or short_description(tx.description, tx.provider),
        "original_description": tx.description,
    }


@router.post("/api/transactions")
def add_transaction(body: ManualTx, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Add a manual transaction. Raises 422 on type or currency mismatch."""
    a = require_account(db, body.account_id)
    if body.kind not in {"ordinary", "transfer", "investment", "ignore"}:
        raise HTTPException(422, "Invalid kind")
    if body.currency is not None and body.currency != a.currency:
        raise HTTPException(422, "Currency mismatch")
    tx = Transaction(
        account_id=a.account_id,
        provider=a.provider,
        date=body.date,
        amount_minor=body.amount_minor,
        currency=a.currency,
        description=neutralize_cell(body.description),
        category=neutralize_cell(body.category),
        note=neutralize_cell(body.note),
        kind=body.kind,
        excluded_from_spending=a.is_virtual or body.kind != "ordinary",
        fingerprint=sha256(("manual:" + uuid.uuid4().hex).encode()).hexdigest(),
        source_details=json.dumps({"source": "manual"}, ensure_ascii=False),
        reconciliation_status="manual",
    )
    db.add(tx)
    db.commit()
    return txview(tx)


@router.patch("/api/transactions/{id}")
def edit_transaction(id: int, body: TxEdit, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Edit a transaction without altering its import fingerprint."""
    tx = db.get(Transaction, id)
    if not tx:
        raise HTTPException(404, "Transazione non trovata")
    data = body.model_dump(exclude_unset=True)
    remember = bool(data.pop("remember_category", False))
    remember_name = bool(data.pop("remember_name", False))
    if data.get("kind", tx.kind) not in {"ordinary", "transfer", "investment", "ignore"}:
        raise HTTPException(422, "Invalid kind")
    if "category" in data and data["category"] is not None:
        data["category"] = data["category"].strip() or None
    if remember and not (data.get("category") or tx.category):
        raise HTTPException(422, "Scegli una categoria da ricordare")
    for k in ("description", "category", "note"):
        if data.get(k):
            data[k] = neutralize_cell(data[k])
    for k, v in data.items():
        setattr(tx, k, v)
    if remember_name:
        key = merchant_key(tx.description)
        label = db.get(TransactionLabel, tx.id)
        if not key or not label or not label.display_name.strip():
            raise HTTPException(
                422, "Inserisci prima un nome breve e usa una causale con commerciante riconoscibile"
            )
        existing = db.get(MerchantNameRule, key)
        if existing:
            existing.display_name = label.display_name.strip()
        else:
            db.add(MerchantNameRule(key=key, display_name=label.display_name.strip()))
    if remember:
        key = merchant_key(tx.description)
        if not key:
            raise HTTPException(422, "Descrizione troppo generica per una regola affidabile")
        rule = db.get(CategoryRule, key)
        if rule:
            rule.category = tx.category
        else:
            db.add(CategoryRule(key=key, category=tx.category))
    state = str(tx.reconciliation_status or "")
    if state == "card_cycle":
        tx.excluded_from_spending = tx.kind != "ordinary"  # reconciled card purchase keeps counting
    elif state == "linked_card":
        tx.excluded_from_spending = True  # lump-sum bank debit stays out of the totals
    else:
        tx.excluded_from_spending = db.get(Account, tx.account_id).is_virtual or tx.kind != "ordinary"
    # Never overwrite a verified PayPal/ING / card link state with a generic "edited" flag.
    if not (state.startswith("linked") or state == "card_cycle"):
        tx.reconciliation_status = "edited_by_user"
    # Do not alter the original fingerprint on edit, so reimports stay idempotent.
    db.commit()
    return txview(tx, rules=category_rules(db))


@router.get("/api/transactions/{id}/comments")
def comments(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """List the comments of a transaction."""
    if not db.get(Transaction, id):
        raise HTTPException(404, "Transazione non trovata")
    return [
        {"id": x.id, "body": x.body, "created_at": x.created_at.isoformat()}
        for x in db.scalars(
            select(TransactionComment)
            .where(TransactionComment.transaction_id == id)
            .order_by(TransactionComment.id)
        )
    ]


@router.post("/api/transactions/{id}/comments")
def add_comment(id: int, body: CommentInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Add a comment, neutralising formula-like text."""
    if not db.get(Transaction, id):
        raise HTTPException(404, "Transazione non trovata")
    c = TransactionComment(transaction_id=id, body=neutralize_cell(body.body.strip()))
    db.add(c)
    db.commit()
    return {"id": c.id}


@router.post("/api/transactions/{id}/similar-preview")
def similar_preview(id: int, body: SimilarInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Preview which similar transactions a bulk edit would change."""
    source = db.get(Transaction, id)
    if not source:
        raise HTTPException(404, "Transazione non trovata")
    key, will, manual, same, loose, total = _similar_candidates(db, source, body)
    labels = {row.transaction_id: row.display_name for row in db.scalars(select(TransactionLabel))}
    will.sort(key=lambda t: (t.date, t.id), reverse=True)
    return {
        "match_key": key,
        "generic": not key,
        "scope": "all_history",
        "total_similar": total,
        "will_change": len(will),
        "loose_count": len(loose),
        "skipped_manual": manual,
        "already_set": same,
        "examples": [_similar_view(t, labels, None, loose) for t in will[:200]],
    }


@router.post("/api/transactions/{id}/identify-web")
def identify_web(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Looks the merchant up online (stdlib HTTP, no keys) and proposes name + category.
    Read-only: nothing is saved until the user confirms through similar-apply."""
    tx = db.get(Transaction, id)
    if not tx:
        raise HTTPException(404, "Transazione non trovata")
    cats = list(CATEGORY_NAMES) + sorted(
        {r.category for r in db.scalars(select(CategoryRule))} - set(CATEGORY_NAMES)
    )
    # Without opt-in the fetcher fails, so no narrative ever leaves the host.
    fetch = None if config.web_lookup_enabled() else wallet_webid.offline
    found = wallet_webid.identify_merchant(tx.description, cats, fetch)
    probe_name = SimilarInput(field="name", value=found["name"] or "x")
    key, will, manual, same, loose, total = _similar_candidates(db, tx, probe_name)
    found.update(
        {
            "transaction_id": tx.id,
            "match_key": key,
            "similar_total": total,
            "loose_count": len(loose),
            "categories": cats,
        }
    )
    return found


@router.post("/api/transactions/{id}/similar-apply")
def similar_apply(id: int, body: SimilarInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Apply a bulk edit to similar transactions and record it for undo."""
    source = db.get(Transaction, id)
    if not source:
        raise HTTPException(404, "Transazione non trovata")
    key, will, manual, same, loose, total = _similar_candidates(db, source, body)
    skip = set(body.exclude_ids)
    targets = [t for t in will if t.id not in skip]
    value = neutralize_cell(" ".join(body.value.split()).strip())
    if not value:
        raise HTTPException(422, "Valore non valido")
    batch = BulkEditBatch(field=body.field, value=value, match_key=key or "", source_transaction_id=source.id)
    db.add(batch)
    db.flush()
    try:
        if body.remember and key:
            rule_key = "sim:" + key
            model = CategoryRule if body.field == "category" else MerchantNameRule
            existing = db.get(model, rule_key)
            batch.rule_key = rule_key
            batch.rule_existed = existing is not None
            if existing is not None:
                batch.rule_previous = existing.category if body.field == "category" else existing.display_name
                if body.field == "category":
                    existing.category = value
                else:
                    existing.display_name = value
            elif body.field == "category":
                db.add(CategoryRule(key=rule_key, category=value))
            else:
                db.add(MerchantNameRule(key=rule_key, display_name=value))
        labels = {
            row.transaction_id: row
            for row in db.scalars(
                select(TransactionLabel).where(
                    TransactionLabel.transaction_id.in_([t.id for t in targets] or [0])
                )
            )
        }
        for tx in targets:
            if body.field == "category":
                db.add(
                    BulkEditItem(
                        batch_id=batch.id, transaction_id=tx.id, old_value=tx.category, new_value=value
                    )
                )
                tx.category = value
            else:
                label = labels.get(tx.id)
                db.add(
                    BulkEditItem(
                        batch_id=batch.id,
                        transaction_id=tx.id,
                        old_value=label.display_name if label else None,
                        new_value=value,
                    )
                )
                if label:
                    label.display_name = value
                else:
                    db.add(TransactionLabel(transaction_id=tx.id, display_name=value))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "batch_id": batch.id,
        "updated": len(targets),
        "skipped_manual": manual,
        "rule_saved": bool(batch.rule_key),
    }


@router.get("/api/bulk-edits")
def list_bulk_edits(limit: int = 10, user=Depends(session_auth), db: Session = Depends(get_db)):
    """List recent bulk edits."""
    if not 1 <= limit <= 50:
        raise HTTPException(422, "Limite non valido")
    rows = db.scalars(select(BulkEditBatch).order_by(BulkEditBatch.id.desc()).limit(limit))
    out = []
    for b in rows:
        count = db.scalar(select(func.count()).select_from(BulkEditItem).where(BulkEditItem.batch_id == b.id))
        out.append(
            {
                "id": b.id,
                "field": b.field,
                "value": b.value,
                "count": int(count or 0),
                "created_at": b.created_at.isoformat(),
                "undone": b.undone_at is not None,
            }
        )
    return out


@router.post("/api/bulk-edits/{batch_id}/undo")
def undo_bulk_edit(batch_id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Revert a bulk edit, leaving rows changed since. Raises 404 or 409."""
    batch = db.get(BulkEditBatch, batch_id)
    if not batch:
        raise HTTPException(404, "Operazione non trovata")
    if batch.undone_at is not None:
        raise HTTPException(409, "Operazione già annullata")
    restored = 0
    kept = 0
    try:
        for item in db.scalars(select(BulkEditItem).where(BulkEditItem.batch_id == batch_id)):
            tx = db.get(Transaction, item.transaction_id)
            if not tx:
                continue
            if batch.field == "category":
                if tx.category != item.new_value:
                    kept += 1
                    continue  # changed again by the user: leave it
                tx.category = item.old_value
                restored += 1
            else:
                label = db.get(TransactionLabel, tx.id)
                if (label.display_name if label else None) != item.new_value:
                    kept += 1
                    continue
                if item.old_value is None:
                    if label:
                        db.delete(label)
                else:
                    label.display_name = item.old_value
                restored += 1
        if batch.rule_key:
            model = CategoryRule if batch.field == "category" else MerchantNameRule
            rule = db.get(model, batch.rule_key)
            if rule is not None:
                if batch.rule_existed:
                    if batch.field == "category":
                        rule.category = batch.rule_previous
                    else:
                        rule.display_name = batch.rule_previous
                else:
                    db.delete(rule)
        batch.undone_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"restored": restored, "kept_because_changed_again": kept}
