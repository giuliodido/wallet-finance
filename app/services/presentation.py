"""Read-only transaction view models."""

import json
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import Account, Transaction
from app.db.models import AccountDetails, CardCycle, CardCycleItem, MerchantNameRule, MovementLink
from app.services.categories import merchant_key, short_description, similarity_key, suggest_category
from app.services.parsers.statement import is_balance_summary


def display_of(tx, extra=None):
    """Return the best display name of a transaction."""
    if extra and extra.get("user_label"):
        return extra["user_label"]
    if extra and extra.get("display_description"):
        return extra["display_description"]
    return short_description(tx.description, tx.provider)


def provider_is(value: str, expected: str):
    """Recognize bank labels without matching arbitrary words such as 'Trading' as ING."""
    bank = re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()
    return bank == expected or bank.startswith(expected + " ")


def paypal_enrichment(db: Session, transaction_ids: list[int]):
    """Display merchant from verified PayPal mirror without rewriting the bank row
    or changing the ING balance, import fingerprint, category, or cashflow."""
    if not transaction_ids:
        return {}
    matches = list(
        db.scalars(
            select(MovementLink).where(
                MovementLink.kind == "paypal_mirror",
                (MovementLink.left_tx_id.in_(transaction_ids))
                | (MovementLink.right_tx_id.in_(transaction_ids)),
            )
        )
    )
    result = {}
    for pair in matches:
        first = db.get(Transaction, pair.left_tx_id)
        second = db.get(Transaction, pair.right_tx_id)
        if not first or not second:
            continue
        first_virtual = db.get(Account, first.account_id).is_virtual
        second_virtual = db.get(Account, second.account_id).is_virtual
        if first_virtual == second_virtual:
            continue
        bank, paypal = (second, first) if first_virtual else (first, second)
        source_kind = db.get(AccountDetails, paypal.account_id).kind
        marker = "paypal" if source_kind == "paypal" else "american express"
        if marker not in bank.description.casefold() and not (
            source_kind == "amex" and "amex" in bank.description.casefold()
        ):
            continue
        if not paypal.description.strip() or is_balance_summary(paypal.description):
            continue
        result[bank.id] = {
            "display_description": ("PayPal" if source_kind == "paypal" else "American Express")
            + " · "
            + paypal.description,
            "linked_paypal_id": paypal.id,
        }
    return result


def learned_transaction_name(tx, extra):
    """Display names from explicit payee rules; never change source transactions."""
    rules = extra.get("name_rules", {})
    key = merchant_key(tx.description)
    if key and key in rules:
        return rules[key]
    sim = similarity_key(tx.description)
    if sim and ("sim:" + sim) in rules:
        return rules["sim:" + sim]
    return None


def merchant_name_rules(db: Session):
    """Return learned merchant display names."""
    return {r.key: r.display_name for r in db.scalars(select(MerchantNameRule))}


def txview(tx, extra=None, rules=None):
    """Serialise a transaction for the interface."""
    extra = extra or {}
    guess = suggest_category(tx.description, rules, tx.kind)
    if not tx.category and extra.get("merchant_category") and extra["merchant_category"] != "Da classificare":
        guess = {"category": extra["merchant_category"], "source": "payment_source", "confidence": "high"}
    label = extra.get("user_label") or learned_transaction_name(tx, extra)
    if label:
        extra = {**extra, "user_label": label}
    return {
        "display_description": display_of(tx, extra),
        "user_label": extra.get("user_label"),
        "category_display": tx.category or guess["category"],
        "category_source": "saved" if tx.category else guess["source"],
        "original_description": tx.description,
        "linked_paypal_id": extra.get("linked_paypal_id"),
        "id": tx.id,
        "account_id": tx.account_id,
        "provider": tx.provider,
        "date": tx.date.isoformat(),
        "amount_minor": tx.amount_minor,
        "currency": tx.currency,
        "description": tx.description,
        "category": tx.category,
        "note": tx.note,
        "kind": tx.kind,
        "excluded_from_spending": tx.excluded_from_spending,
        "linked_transaction_id": tx.linked_transaction_id,
        "reconciliation_status": tx.reconciliation_status,
        "raw": json.loads(tx.source_details),
    }


def _with_cards(db: Session, views: list):
    """Adds `card_cycle` to rows that belong to an American Express settlement."""
    ids = [v["id"] for v in views]
    if not ids:
        return views
    info = {}
    for c in db.scalars(
        select(CardCycle).where(
            CardCycle.status != "dismissed",
            (CardCycle.bank_tx_id.in_(ids)) | (CardCycle.payment_tx_id.in_(ids)),
        )
    ):
        base = {"id": c.id, "status": c.status, "count": c.item_count}
        if c.bank_tx_id in ids:
            info[c.bank_tx_id] = {**base, "role": "bank"}
        if c.payment_tx_id in ids:
            info[c.payment_tx_id] = {**base, "role": "payment"}
    for it, c in db.execute(
        select(CardCycleItem, CardCycle)
        .join(CardCycle, CardCycle.id == CardCycleItem.cycle_id)
        .where(CardCycleItem.tx_id.in_(ids), CardCycle.status == "exact")
    ):
        info[it.tx_id] = {"id": c.id, "status": c.status, "count": c.item_count, "role": "item"}
    for v in views:
        v["card_cycle"] = info.get(v["id"])
        if v["card_cycle"] and v["card_cycle"]["role"] == "bank" and v["card_cycle"]["count"]:
            v["display_description"] = "American Express · " + str(v["card_cycle"]["count"]) + " movimenti"
    return views
