"""Conservative matching of related movements."""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import Account, Transaction
from app.db.models import AccountDetails, MovementLink, PaymentSourceLink, TransactionLabel
from app.schemas import SimilarInput
from app.services.categories import loose_match, short_description, similarity_key, suggest_category
from app.services.ledger import category_rules, genuine_transactions_clause


def _bulk_category_candidates(db: Session):
    rules = category_rules(db)
    candidates = []
    unresolved = 0
    for tx in db.scalars(
        select(Transaction).where(
            Transaction.kind == "ordinary",
            ((Transaction.category.is_(None)) | (Transaction.category == "Da classificare")),
        )
    ):
        guess = suggest_category(tx.description, rules, tx.kind)
        if (
            guess["confidence"] == "high"
            and guess["source"] in {"rule", "user"}
            and guess["category"] != "Da classificare"
        ):
            candidates.append((tx, guess))
        else:
            unresolved += 1
    return candidates, unresolved


def _link_suggestions(db: Session, limit: int = 2000):
    """Conservative one-to-one PayPal/Amex -> funding account pairs. An ING row wanted by more than
    one PayPal row is ambiguous and dropped (never guess)."""
    recent = db.scalars(select(Transaction).order_by(Transaction.date.desc()).limit(limit)).all()
    used = {v for pair in db.scalars(select(MovementLink)).all() for v in (pair.left_tx_id, pair.right_tx_id)}
    accounts = {a.account_id: a for a in db.scalars(select(Account))}
    choices = []
    for tx in recent:
        if tx.id in used or tx.amount_minor >= 0:
            continue
        source = accounts.get(tx.account_id)
        if not source or not source.is_virtual:
            continue
        kind = db.get(AccountDetails, tx.account_id).kind
        funding = db.get(PaymentSourceLink, tx.account_id)
        marker = "paypal" if kind == "paypal" else "amex"
        pool = [
            b
            for b in recent
            if b.id not in used
            and b.id != tx.id
            and not accounts[b.account_id].is_virtual
            and (not funding or b.account_id == funding.funding_account_id)
            and b.amount_minor == tx.amount_minor
            and b.currency == tx.currency
            and abs((b.date - tx.date).days) <= 3
            and (
                marker in b.description.casefold()
                or (kind == "amex" and "american express" in b.description.casefold())
            )
        ]
        if len(pool) == 1:
            choices.append(
                {
                    "paypal_id": tx.id,
                    "ing_id": pool[0].id,
                    "amount_minor": tx.amount_minor,
                    "currency": tx.currency,
                    "date": tx.date.isoformat(),
                    "source": kind,
                }
            )
    wanted = defaultdict(int)
    for c in choices:
        wanted[c["ing_id"]] += 1
    return [c for c in choices if wanted[c["ing_id"]] == 1]


def _similar_candidates(db: Session, source: Transaction, body: SimilarInput):
    """Scans the WHOLE transactions table (never just the page shown in the browser).
    Returns key, movements that would change, count protected (already hand-set to another value),
    count already equal, ids matched only loosely, and the real total of similar movements."""
    key = similarity_key(source.description, source.provider)
    if not key:
        return key, [], 0, 0, set(), 0
    statement = select(Transaction).where(Transaction.id != source.id, genuine_transactions_clause())
    if body.account_only:
        statement = statement.where(Transaction.account_id == source.account_id)
    if body.field == "category":
        statement = statement.where(Transaction.kind == "ordinary")
    labels = {row.transaction_id: row.display_name for row in db.scalars(select(TransactionLabel))}
    will = []
    manual = 0
    same = 0
    loose = set()
    total = 0
    for tx in db.scalars(statement):
        k2 = similarity_key(tx.description, tx.provider)
        if k2 != key:
            if not (body.include_loose and k2 and loose_match(key, k2)):
                continue
            is_loose = True
        else:
            is_loose = False
        total += 1
        if body.field == "category":
            current = tx.category if tx.category and tx.category != "Da classificare" else None
            if current == body.value:
                same += 1
                continue
            if current is not None and not body.include_manual:
                manual += 1
                continue
        else:
            current = labels.get(tx.id)
            if current == body.value:
                same += 1
                continue
            if current is not None and not body.include_manual:
                manual += 1
                continue
        will.append(tx)
        if is_loose:
            loose.add(tx.id)
    return key, will, manual, same, loose, total


def _similar_view(tx, labels, rules, loose=()):
    return {
        "loose": tx.id in loose,
        "id": tx.id,
        "date": tx.date.isoformat(),
        "amount_minor": tx.amount_minor,
        "currency": tx.currency,
        "display": labels.get(tx.id) or short_description(tx.description, tx.provider),
        "category": tx.category,
    }
