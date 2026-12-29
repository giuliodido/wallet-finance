"""HTTP endpoints: analytics."""

from collections import defaultdict
from datetime import date as CalendarDate
from decimal import ROUND_HALF_EVEN, Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import Transaction, get_db
from app.db.models import AccountDetails, Ownership
from app.security.auth import session_auth
from app.services.ledger import (
    category_of,
    category_rules,
    deposit_views,
    genuine_transactions_clause,
    snapshot,
)

router = APIRouter()


@router.get("/api/dashboard")
def dashboard(
    account_ids: str = "",
    person_ids: str = "",
    kinds: str = "",
    user=Depends(session_auth),
    db: Session = Depends(get_db),
):
    """Return balances and totals filtered by account, person and account type."""
    account_rows, positions, fx = snapshot(db)
    ids = set(x for x in account_ids.split(",") if x)
    people_filter = set(int(x) for x in person_ids.split(",") if x.isdigit())
    types = set(x for x in kinds.split(",") if x)
    selected = []
    native = defaultdict(int)
    bucket = defaultdict(int)
    eur_total = Decimal(0)
    unresolved = []
    for a in account_rows:
        if not a["included"]:
            continue
        if ids and a["account_id"] not in ids:
            continue
        if types and ("brokerage" if a["kind"] in {"forex", "crypto"} else a["kind"]) not in types:
            continue
        shares = a["owners"]
        share = Decimal(1)
        if people_filter:
            share = Decimal(sum(o["share_percent"] for o in shares if o["person_id"] in people_filter)) / 100
            if share == 0:
                continue
        value = a["balance_minor"]
        holding_groups = defaultdict(int)
        if a["balance_mode"] == "holdings":
            for p in positions.get(a["account_id"], []):
                if p["value_minor"] is None:
                    unresolved.append(a["name"] + ": prezzo mancante per " + p["symbol"])
                else:
                    holding_groups[p["currency"]] += p["value_minor"]
            # Manual investment positions are the full account valuation in holdings mode.
            if not holding_groups:
                value = None
        if a["is_virtual"]:
            value = None
        if a["is_virtual"]:
            amounts = {}
        elif a["balance_mode"] == "holdings":
            amounts = dict(holding_groups)
        else:
            amounts = {a["currency"]: value} if value is not None else {}
        if not amounts and not a["is_virtual"]:
            unresolved.append(a["name"] + ": saldo/valorizzazione da verificare")
        selected.append({**a, "owner_weight_percent": float(share * 100), "valuation_by_currency": amounts})
        for currency, minor in amounts.items():
            portion = int((Decimal(minor) * share).to_integral_value())
            native[currency] += portion
            if currency in fx:
                euro = (Decimal(portion) * fx[currency]).quantize(Decimal(1), rounding=ROUND_HALF_EVEN)
                eur_total += euro
                bucket["brokerage" if a["kind"] in {"forex", "crypto"} else a["kind"]] += int(euro)
            else:
                unresolved.append("Tasso EUR/" + currency + " mancante per " + a["name"])
    # Only report an aggregate when every account has a verifiable value.
    complete = not unresolved
    selected_ids = {a["account_id"] for a in selected}
    return {
        "accounts": selected,
        "by_currency_minor": dict(native),
        "total_eur_minor": int(eur_total) if complete else None,
        "partial_known_eur_minor": int(eur_total),
        "complete": complete,
        "issues": sorted(set(unresolved)),
        "by_kind_known_eur_minor": dict(bucket),
        "holdings": {
            account_id: assets for account_id, assets in positions.items() if account_id in selected_ids
        },
        "deposits": [dep for dep in deposit_views(db) if dep["account_id"] in selected_ids],
    }


@router.get("/api/analytics")
def analytics(
    account_ids: str = "",
    person_ids: str = "",
    kinds: str = "",
    category: str = "",
    date_from: CalendarDate | None = None,
    date_to: CalendarDate | None = None,
    user=Depends(session_auth),
    db: Session = Depends(get_db),
):
    """Return income and spending aggregates. Raises 422 on an inverted date range."""
    if date_from and date_to and date_to < date_from:
        raise HTTPException(422, "La data finale precede quella iniziale")
    ids = set(x for x in account_ids.split(",") if x)
    persons = {int(x) for x in person_ids.split(",") if x.isdigit()}
    allowed_kinds = {x for x in kinds.split(",") if x}
    details = {d.account_id: d for d in db.scalars(select(AccountDetails))}
    shares = defaultdict(dict)
    for ownership in db.scalars(select(Ownership)):
        shares[ownership.account_id][ownership.person_id] = ownership.share_percent
    months = defaultdict(lambda: {"income_minor": 0, "expenses_minor": 0})
    categories = defaultdict(int)
    by_currency = defaultdict(lambda: {"income_minor": 0, "expenses_minor": 0})
    rules = category_rules(db)
    statement = select(Transaction).where(
        Transaction.kind == "ordinary",
        Transaction.excluded_from_spending.is_(False),
        genuine_transactions_clause(),
    )
    if date_from:
        statement = statement.where(Transaction.date >= date_from)
    if date_to:
        statement = statement.where(Transaction.date <= date_to)
    for tx in db.scalars(statement):
        if ids and tx.account_id not in ids:
            continue
        detail = details.get(tx.account_id)
        if detail is None or not (detail.included or detail.kind in {"amex", "paypal"}):
            continue
        if allowed_kinds and detail.kind not in allowed_kinds:
            continue
        tx_category = category_of(tx, rules)
        # Capital movements are not consumption, even when an imported bank
        # describes them as ordinary transactions.
        if tx_category in {"Trasferimenti", "Investimenti e risparmio", "Prelievi e contanti"}:
            continue
        if category and tx_category != category:
            continue
        weight = (
            Decimal(sum(shares[tx.account_id].get(person_id, 0) for person_id in persons)) / 100
            if persons
            else Decimal(1)
        )
        if weight <= 0:
            continue
        amount = int((Decimal(tx.amount_minor) * weight).to_integral_value())
        month = tx.date.strftime("%Y-%m")
        if amount >= 0:
            by_currency[tx.currency]["income_minor"] += amount
            if tx.currency == "EUR":
                months[month]["income_minor"] += amount
        else:
            by_currency[tx.currency]["expenses_minor"] += -amount
            if tx.currency == "EUR":
                months[month]["expenses_minor"] += -amount
                categories[tx_category] += -amount
    return {
        "monthly_eur": [{"month": k, **v} for k, v in sorted(months.items())[-12:]],
        "expenses_by_category_eur": [
            {"category": k, "amount_minor": v} for k, v in sorted(categories.items(), key=lambda kv: -kv[1])
        ],
        "by_currency": dict(by_currency),
        "expense_total_eur_minor": sum(categories.values()),
        "filters": {
            "category": category,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None,
        },
    }
