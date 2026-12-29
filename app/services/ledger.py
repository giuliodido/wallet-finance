"""Balance, valuation and portfolio rules."""

from collections import defaultdict
from datetime import date as CalendarDate
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.database import Account, Transaction
from app.db.models import (
    AccountDetails,
    CategoryRule,
    Deposit,
    FxRate,
    Holding,
    ManualSnapshot,
    Ownership,
    PaymentSourceLink,
    Person,
)
from app.services.categories import suggest_category

SUMMARY_NORMALIZED = (
    "saldo iniziale",
    "saldo finale",
    "saldo di apertura",
    "saldo di chiusura",
    "saldo precedente",
    "opening balance",
    "closing balance",
    "initial balance",
    "final balance",
    "saldo inizio trimestre",
    "saldo fine trimestre",
    "saldo inizio periodo",
    "saldo fine periodo",
    "saldo iniziale del periodo",
    "saldo finale del periodo",
)


def genuine_transactions_clause():
    # Remove legacy imported opening/closing balance rows from EVERY calculated balance
    # before the user explicitly runs the available physical repair tool.
    """SQL filter that excludes balance summary rows."""
    return func.lower(func.trim(Transaction.description)).notin_(SUMMARY_NORMALIZED)


def category_rules(db: Session):
    """Return learned category rules keyed by description."""
    return {row.key: row.category for row in db.scalars(select(CategoryRule))}


def category_of(tx, rules=None):
    """Return the stored category, else the suggested one."""
    if tx.category:
        return tx.category
    return suggest_category(tx.description, rules, tx.kind)["category"]


TYPES = {
    "checking",
    "savings",
    "deposit",
    "brokerage",
    "crypto",
    "forex",
    "paypal",
    "amex",
    "cash",
    "pension",
    "credit",
    "loan",
    "other",
}


ASSETS = {"etf", "stock", "bond", "crypto", "forex", "fund", "commodity", "other"}


MODES = {"ledger", "manual", "holdings"}


def require_account(db, id):
    """Return the account. Raises HTTPException 404."""
    acc = db.get(Account, id)
    if not acc:
        raise HTTPException(404, "Conto non trovato")
    return acc


def account_view(acc, details, db):
    """Serialise an account with its computed balance and owners."""
    owners = db.execute(
        select(Ownership, Person)
        .join(Person, Person.id == Ownership.person_id)
        .where(Ownership.account_id == acc.account_id)
    ).all()
    total = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_minor), 0)).where(
            Transaction.account_id == acc.account_id, genuine_transactions_clause()
        )
    )
    if details.balance_mode == "manual":
        balance = details.manual_balance_minor
    elif details.balance_mode == "ledger":
        balance = acc.opening_balance_minor + int(total) if acc.opening_balance_minor is not None else None
    else:
        balance = None  # holdings are valued separately and can have different currencies
    funding = db.get(PaymentSourceLink, acc.account_id)
    return {
        "account_id": acc.account_id,
        "name": details.name,
        "provider": acc.provider,
        "funding_account_id": funding.funding_account_id if funding else None,
        "kind": details.kind,
        "currency": acc.currency,
        "group_name": details.group_name,
        "note": details.note,
        "included": details.included and not acc.is_virtual,
        "is_virtual": acc.is_virtual,
        "balance_mode": details.balance_mode,
        "opening_balance_minor": acc.opening_balance_minor,
        "manual_balance_minor": details.manual_balance_minor,
        "balance_minor": balance,
        "transaction_change_minor": int(total),
        "owners": [
            {"person_id": p.id, "name": p.name, "share_percent": share.share_percent} for share, p in owners
        ],
    }


SNAPSHOT_TYPES = {
    "account_total",
    "cash_available",
    "invested_amount",
    "unrealized_pnl",
    "capital_in",
    "capital_out",
    "margin_used",
    "collateral",
    "credit_debt",
    "other",
}


def snapshot_value(row):
    """Serialise a manual valuation."""
    return {
        "id": row.id,
        "account_id": row.account_id,
        "value_type": row.value_type,
        "label": row.label,
        "amount_minor": row.amount_minor,
        "as_of": row.as_of.isoformat(),
        "notes": row.notes,
        "apply_to_total": row.applied_to_balance,
        "created_at": row.created_at.isoformat(),
    }


def sync_manual_balance(db, account_id):
    """A balance snapshot is a total REPLACEMENT. Never add cash, holdings or P&L."""
    d = db.get(AccountDetails, account_id)
    applied = db.scalar(
        select(ManualSnapshot)
        .where(ManualSnapshot.account_id == account_id, ManualSnapshot.applied_to_balance.is_(True))
        .order_by(ManualSnapshot.as_of.desc(), ManualSnapshot.id.desc())
    )
    d.manual_balance_minor = applied.amount_minor if applied else None
    d.updated_at = datetime.now(timezone.utc)


def investment_account_overview(db: Session):
    """Balance history is not a return calculation unless external capital flows
    are excluded. Each account is independent; never sum a deposit contract twice."""
    out = []
    for account, details in db.execute(
        select(Account, AccountDetails).join(AccountDetails, AccountDetails.account_id == Account.account_id)
    ):
        if details.kind not in {"brokerage", "forex", "crypto"}:
            continue
        snapshots = list(
            db.scalars(
                select(ManualSnapshot)
                .where(ManualSnapshot.account_id == account.account_id)
                .order_by(ManualSnapshot.as_of, ManualSnapshot.id)
            )
        )
        values = [s for s in snapshots if s.value_type == "account_total"]
        latest = values[-1] if values else None
        initial = account.opening_balance_minor
        if initial is None and values:
            initial = values[0].amount_minor
        # A dated valuation that precedes every recorded capital flow is the true starting
        # point. A hand-typed "opening capital" that already contains those deposits would
        # otherwise be counted twice (opening + deposits).
        flow_dates = [s.as_of for s in snapshots if s.value_type in {"capital_in", "capital_out"}]
        start_from_first = bool(
            values
            and flow_dates
            and values[0].as_of <= min(flow_dates)
            and account.opening_balance_minor is not None
            and values[0].amount_minor != account.opening_balance_minor
        )
        if start_from_first:
            initial = values[0].amount_minor
        current = (
            latest.amount_minor
            if latest
            else details.manual_balance_minor
            if details.balance_mode == "manual"
            else None
        )
        # With an explicit opening capital, every flow counts. Cut at the first valuation
        # only when that valuation itself is the starting point.
        baseline = (
            values[0] if values and (account.opening_balance_minor is None or start_from_first) else None
        )
        changes = [
            s
            for s in snapshots
            if s.value_type in {"capital_in", "capital_out"}
            and (baseline is None or (s.as_of, s.id) > (baseline.as_of, baseline.id))
            and (latest is None or (s.as_of, s.id) <= (latest.as_of, latest.id))
        ]
        inflows = sum(s.amount_minor for s in changes if s.value_type == "capital_in")
        outflows = sum(s.amount_minor for s in changes if s.value_type == "capital_out")
        net = None if current is None or initial is None else (current - initial - inflows + outflows)
        out.append(
            {
                "account_id": account.account_id,
                "name": details.name,
                "provider": account.provider,
                "kind": details.kind,
                "currency": account.currency,
                "initial_minor": initial,
                "current_minor": current,
                "contributed_minor": inflows,
                "withdrawn_minor": outflows,
                "profit_ex_flows_minor": net,
                "profit_percent": round(net / (initial + inflows) * 100, 2)
                if net is not None and initial + inflows > 0
                else None,
                "latest_date": latest.as_of.isoformat() if latest else None,
                "history": [
                    {"id": row.id, "date": row.as_of.isoformat(), "value_minor": row.amount_minor}
                    for row in values
                ],
            }
        )
    return out


INVESTMENT_KINDS = {"brokerage", "forex", "crypto"}


def _investment_base(db: Session, account: Account, details: AccountDetails):
    """Latest known total plus capital flows recorded after it (never double counted)."""
    latest = db.scalar(
        select(ManualSnapshot)
        .where(ManualSnapshot.account_id == account.account_id, ManualSnapshot.value_type == "account_total")
        .order_by(ManualSnapshot.as_of.desc(), ManualSnapshot.id.desc())
    )
    start = (
        latest.amount_minor
        if latest
        else details.manual_balance_minor
        if details.balance_mode == "manual" and details.manual_balance_minor is not None
        else account.opening_balance_minor
    )
    flows = [
        s
        for s in db.scalars(
            select(ManualSnapshot)
            .where(
                ManualSnapshot.account_id == account.account_id,
                ManualSnapshot.value_type.in_(["capital_in", "capital_out"]),
            )
            .order_by(ManualSnapshot.as_of, ManualSnapshot.id)
        )
        if latest is None or (s.as_of, s.id) > (latest.as_of, latest.id)
    ]
    net = sum((s.amount_minor if s.value_type == "capital_in" else -s.amount_minor) for s in flows)
    return latest, start, flows, net


def decimal_pos(s):
    """Parse a non-negative decimal. Raises HTTPException 422."""
    try:
        n = Decimal(str(s))
    except InvalidOperation:
        raise HTTPException(422, "Quantità/prezzo non valido")
    if not n.is_finite() or n < 0 or abs(n.as_tuple().exponent) > 12:
        raise HTTPException(422, "Quantità/prezzo non valido")
    return n


def holding_views(db: Session):
    """Serialise positions with market value."""
    out = []
    for p in db.scalars(select(Holding).order_by(Holding.name)):
        price = Decimal(p.price_minor) / 100 if p.price_minor is not None else None
        # Crypto fractional sub-cent prices are stored precisely as text if available
        if getattr(p, "unit_price", None) is not None:
            price = Decimal(p.unit_price)
        value = (
            int((decimal_pos(p.quantity) * price * 100).to_integral_value()) if price is not None else None
        )
        out.append(
            {
                "id": p.id,
                "account_id": p.account_id,
                "symbol": p.symbol,
                "name": p.name,
                "asset_type": p.asset_type,
                "currency": p.currency,
                "quantity": p.quantity,
                "price_per_unit": str(price) if price is not None else None,
                "price_date": p.price_date.isoformat() if p.price_date else None,
                "cost_minor": p.cost_minor,
                "value_minor": value,
                "pnl_minor": value - p.cost_minor if value is not None and p.cost_minor is not None else None,
                "notes": p.notes,
            }
        )
    return out


def deposit_views(db: Session):
    """Serialise term deposits with accrued interest."""
    out = []
    for dep in db.scalars(select(Deposit).order_by(Deposit.maturity_date)):
        days = (dep.maturity_date - dep.start_date).days
        gross = (
            Decimal(dep.principal_minor) * Decimal(str(dep.annual_rate_percent)) / 100 * Decimal(days) / 365
        )
        net = gross * (1 - Decimal(str(dep.tax_percent)) / 100)
        remaining = (dep.maturity_date - CalendarDate.today()).days
        out.append(
            {
                "id": dep.id,
                "account_id": dep.account_id,
                "label": dep.label,
                "principal_minor": dep.principal_minor,
                "annual_rate_percent": float(dep.annual_rate_percent),
                "start_date": dep.start_date.isoformat(),
                "maturity_date": dep.maturity_date.isoformat(),
                "tax_percent": float(dep.tax_percent),
                "notes": dep.notes,
                "days_to_maturity": remaining,
                "estimated_gross_interest_minor": int(gross),
                "estimated_net_interest_minor": int(net),
            }
        )
    return out


def snapshot(db):
    """Return account views, positions and exchange rates."""
    account_rows = [
        account_view(a, d, db)
        for a, d in db.execute(
            select(Account, AccountDetails).join(
                AccountDetails, Account.account_id == AccountDetails.account_id
            )
        )
    ]
    positions = holding_views(db)
    positions_by_account = defaultdict(list)
    for p in positions:
        positions_by_account[p["account_id"]].append(p)
    fx = {"EUR": Decimal(1)}
    for rate in db.scalars(select(FxRate)):
        fx[rate.code] = Decimal(rate.eur_per_unit)
    return account_rows, positions_by_account, fx
