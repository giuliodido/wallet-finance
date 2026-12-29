"""HTTP endpoints: reconciliation."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.database import Account, Transaction, get_db
from app.db.models import CardCycle, CardCycleItem, MovementLink, TransactionLabel
from app.schemas import LinkInput
from app.security.auth import session_auth
from app.services.categories import short_description
from app.services.ledger import category_of, category_rules
from app.services.matching import _link_suggestions
from app.services.parsers import amex as wallet_amex

router = APIRouter()


@router.get("/api/links/suggestions")
def suggestions(user=Depends(session_auth), db: Session = Depends(get_db)):
    # Never auto-post or auto-delete: the UI shows the pairs and the user confirms.
    """Suggest transaction pairs that look like the same money movement."""
    return _link_suggestions(db)[:500]


@router.post("/api/reconciliation/paypal/link-all")
def paypal_link_all(user=Depends(session_auth), db: Session = Depends(get_db)):
    """Links every unambiguous PayPal/Amex -> funding-account pair in ONE atomic transaction.
    Descriptions are untouched (the 'PayPal · merchant' label is built at read time from the link),
    the card-side row is excluded from spending so nothing is counted twice."""
    pairs = _link_suggestions(db)
    linked = 0
    skipped = 0
    try:
        for c in pairs:
            left = db.get(Transaction, c["paypal_id"])
            right = db.get(Transaction, c["ing_id"])
            if (
                not left
                or not right
                or left.amount_minor != right.amount_minor
                or left.currency != right.currency
            ):
                skipped += 1
                continue
            if db.scalar(
                select(MovementLink.id).where(
                    MovementLink.left_tx_id.in_([left.id, right.id])
                    | MovementLink.right_tx_id.in_([left.id, right.id])
                )
            ):
                skipped += 1
                continue
            db.add(MovementLink(left_tx_id=left.id, right_tx_id=right.id, kind="paypal_mirror"))
            left.excluded_from_spending = True
            left.reconciliation_status = "linked_ing"
            right.reconciliation_status = "linked_paypal"
            db.flush()
            linked += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"ok": True, "linked": linked, "skipped": skipped}


@router.post("/api/links")
def add_link(body: LinkInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Link two transactions as confirmed by the user. Raises 422."""
    left = db.get(Transaction, body.left_tx_id)
    right = db.get(Transaction, body.right_tx_id)
    if not left or not right or left.id == right.id:
        raise HTTPException(422, "Movimenti non validi")
    if body.kind not in {"transfer", "paypal_mirror"}:
        raise HTTPException(422, "Tipo collegamento non valido")
    if left.currency != right.currency:
        raise HTTPException(422, "Valute diverse: riconciliazione manuale necessaria")
    if body.kind == "paypal_mirror" and not (
        left.amount_minor == right.amount_minor
        and db.get(Account, left.account_id).is_virtual != db.get(Account, right.account_id).is_virtual
        and abs((left.date - right.date).days) <= 3
    ):
        raise HTTPException(422, "Doppio PayPal non compatibile")
    if body.kind == "transfer" and not (
        left.account_id != right.account_id
        and left.amount_minor + right.amount_minor == 0
        and abs((left.date - right.date).days) <= 7
    ):
        raise HTTPException(422, "I trasferimenti devono avere conti diversi, segni opposti e date vicine")
    if db.scalar(
        select(MovementLink.id).where(
            (MovementLink.left_tx_id.in_([left.id, right.id]))
            | (MovementLink.right_tx_id.in_([left.id, right.id]))
        )
    ):
        raise HTTPException(409, "Almeno un movimento è già collegato")
    db.add(MovementLink(left_tx_id=left.id, right_tx_id=right.id, kind=body.kind))
    if body.kind == "transfer":
        left.kind = "transfer"
        right.kind = "transfer"
        left.excluded_from_spending = True
        right.excluded_from_spending = True
    else:
        for tx in (left, right):
            if db.get(Account, tx.account_id).is_virtual:
                tx.excluded_from_spending = True
                tx.reconciliation_status = "linked_ing"
            else:
                tx.reconciliation_status = "linked_paypal"
    db.commit()
    return {"ok": True}


@router.post("/api/cards/reconcile")
def cards_reconcile(user=Depends(session_auth), db: Session = Depends(get_db)):
    """Match card billing cycles against bank debits."""
    return wallet_amex.reconcile_cards(db)


@router.get("/api/transactions/{id}/card-cycle")
def card_cycle_detail(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Return the card cycle behind a transaction. Raises 404."""
    c = wallet_amex.cycle_for_tx(db, id)
    if not c or c.status == "dismissed":
        raise HTTPException(404, "Nessun addebito American Express collegato")
    ids = [i.tx_id for i in db.scalars(select(CardCycleItem).where(CardCycleItem.cycle_id == c.id))]
    txs = sorted(
        db.scalars(select(Transaction).where(Transaction.id.in_(ids or [0]))),
        key=lambda t: (t.date, t.id),
        reverse=True,
    )
    rules = category_rules(db)
    labels = {row.transaction_id: row.display_name for row in db.scalars(select(TransactionLabel))}
    bank = db.get(Transaction, c.bank_tx_id) if c.bank_tx_id else None
    pay = db.get(Transaction, c.payment_tx_id)
    items = [
        {
            "id": t.id,
            "date": t.date.isoformat(),
            "amount_minor": t.amount_minor,
            "currency": t.currency,
            "description": t.description,
            "display": labels.get(t.id) or short_description(t.description, t.provider),
            "category": category_of(t, rules),
        }
        for t in txs
    ]
    by_cat = {}
    for i in items:
        by_cat[i["category"]] = by_cat.get(i["category"], 0) - i["amount_minor"]
    return {
        "id": c.id,
        "status": c.status,
        "amount_minor": c.amount_minor,
        "currency": pay.currency,
        "bank": {
            "id": bank.id,
            "date": bank.date.isoformat(),
            "amount_minor": bank.amount_minor,
            "description": bank.description,
        }
        if bank
        else None,
        "payment_date": pay.date.isoformat(),
        "period_start": c.period_start.isoformat() if c.period_start else None,
        "period_end": c.period_end.isoformat() if c.period_end else None,
        "count": len(items),
        "items_total_minor": -sum(i["amount_minor"] for i in items),
        "by_category": sorted(
            ({"category": k, "amount_minor": v} for k, v in by_cat.items()), key=lambda x: -x["amount_minor"]
        ),
        "items": items,
    }


@router.delete("/api/card-cycles/{id}")
def card_cycle_dismiss(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Wrong match? Undo: spending flags are restored and the pairing is not recreated automatically."""
    c = db.get(CardCycle, id)
    if not c:
        raise HTTPException(404, "Collegamento non trovato")
    wallet_amex.revert_flags(db, c)
    db.execute(delete(CardCycleItem).where(CardCycleItem.cycle_id == c.id))
    c.status = "dismissed"
    c.item_count = 0
    db.commit()
    return {"ok": True}
