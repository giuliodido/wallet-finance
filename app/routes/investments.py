"""HTTP endpoints: investments."""

import json
import uuid
from hashlib import sha256

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import Account, Transaction, get_db
from app.db.models import AccountDetails, ManualSnapshot
from app.schemas import ApplyFlowsInput, CapitalFlowInput, ManualValueInput, MonthlyPerformanceInput
from app.security.auth import session_auth
from app.services.ledger import (
    INVESTMENT_KINDS,
    SNAPSHOT_TYPES,
    _investment_base,
    investment_account_overview,
    require_account,
    snapshot_value,
    sync_manual_balance,
)

router = APIRouter()


@router.post("/api/investments/monthly-change")
def record_monthly_performance(
    body: MonthlyPerformanceInput, user=Depends(session_auth), db: Session = Depends(get_db)
):
    """Record a monthly gain or loss on an investment account."""
    account = require_account(db, body.account_id)
    details = db.get(AccountDetails, account.account_id)
    if details.kind not in {"brokerage", "forex", "crypto"}:
        raise HTTPException(422, "Questa registrazione è disponibile solo per gli investimenti")
    latest = db.scalar(
        select(ManualSnapshot)
        .where(ManualSnapshot.account_id == account.account_id, ManualSnapshot.value_type == "account_total")
        .order_by(ManualSnapshot.as_of.desc(), ManualSnapshot.id.desc())
    )
    if latest and latest.as_of > body.as_of:
        raise HTTPException(422, "Non puoi registrare una variazione prima dell'ultima valutazione")
    previous = (
        latest.amount_minor
        if latest
        else details.manual_balance_minor
        if details.balance_mode == "manual" and details.manual_balance_minor is not None
        else account.opening_balance_minor
    )
    if previous is None:
        raise HTTPException(422, "Inserisci prima il capitale iniziale del conto")
    flows = list(
        db.scalars(
            select(ManualSnapshot).where(
                ManualSnapshot.account_id == account.account_id,
                ManualSnapshot.value_type.in_(["capital_in", "capital_out"]),
                ManualSnapshot.as_of <= body.as_of,
            )
        )
    )
    change = sum(
        (s.amount_minor if s.value_type == "capital_in" else -s.amount_minor)
        for s in flows
        if latest is None or (s.as_of, s.id) > (latest.as_of, latest.id)
    )
    current = int(previous) + change + body.amount_minor
    row = ManualSnapshot(
        account_id=account.account_id,
        value_type="account_total",
        amount_minor=current,
        as_of=body.as_of,
        label=body.label.strip(),
        notes=body.notes,
        applied_to_balance=True,
    )
    db.add(row)
    db.flush()
    sync_manual_balance(db, account.account_id)
    details.balance_mode = "manual"
    db.commit()
    return {
        "valuation": snapshot_value(row),
        "period_change_minor": body.amount_minor,
        "external_flows_minor": change,
    }


@router.get("/api/investments/overview")
def investment_overview(user=Depends(session_auth), db: Session = Depends(get_db)):
    """Summarise investment accounts."""
    return investment_account_overview(db)


@router.get("/api/manual-values")
def manual_values(account_id: str = "", user=Depends(session_auth), db: Session = Depends(get_db)):
    """List manual valuations and capital flows, optionally for one account."""
    if account_id:
        require_account(db, account_id)
    statement = select(ManualSnapshot)
    if account_id:
        statement = statement.where(ManualSnapshot.account_id == account_id)
    return [
        snapshot_value(x)
        for x in db.scalars(
            statement.order_by(ManualSnapshot.as_of.desc(), ManualSnapshot.id.desc()).limit(1000)
        )
    ]


@router.post("/api/manual-values")
def add_manual_value(body: ManualValueInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Record a manual valuation or capital flow. Raises 422."""
    account = require_account(db, body.account_id)
    if body.value_type not in SNAPSHOT_TYPES:
        raise HTTPException(422, "Tipo di valore non riconosciuto")
    if body.value_type in {"capital_in", "capital_out"} and body.amount_minor <= 0:
        raise HTTPException(422, "Versamenti e prelievi devono essere importi positivi")
    if body.apply_to_total and body.value_type != "account_total":
        raise HTTPException(
            422, "Solo il saldo TOTALE può sostituire il patrimonio del conto; i componenti sono informativi"
        )
    row = ManualSnapshot(
        account_id=account.account_id,
        value_type=body.value_type,
        label=body.label.strip(),
        amount_minor=body.amount_minor,
        as_of=body.as_of,
        notes=body.notes,
        applied_to_balance=body.apply_to_total,
    )
    db.add(row)
    db.flush()
    if body.apply_to_total:
        sync_manual_balance(db, account.account_id)
        db.get(AccountDetails, account.account_id).balance_mode = "manual"
    db.commit()
    return snapshot_value(row)


@router.put("/api/manual-values/{id}")
def edit_manual_value(
    id: int, body: ManualValueInput, user=Depends(session_auth), db: Session = Depends(get_db)
):
    """Update a manual record; it cannot move to another account."""
    row = db.get(ManualSnapshot, id)
    if not row:
        raise HTTPException(404, "Valore manuale non trovato")
    if body.account_id != row.account_id:
        raise HTTPException(422, "Non puoi spostare una valorizzazione su un altro conto")
    if body.value_type in {"capital_in", "capital_out"} and body.amount_minor <= 0:
        raise HTTPException(422, "Versamenti e prelievi devono essere importi positivi")
    if body.value_type not in SNAPSHOT_TYPES or (body.apply_to_total and body.value_type != "account_total"):
        raise HTTPException(422, "Un componente non può sostituire il saldo totale")
    was_applied = row.applied_to_balance
    row.value_type = body.value_type
    row.label = body.label.strip()
    row.amount_minor = body.amount_minor
    row.as_of = body.as_of
    row.notes = body.notes
    row.applied_to_balance = body.apply_to_total
    db.flush()
    if was_applied or body.apply_to_total:
        sync_manual_balance(db, row.account_id)
    if body.apply_to_total:
        db.get(AccountDetails, row.account_id).balance_mode = "manual"
    db.commit()
    return snapshot_value(row)


@router.delete("/api/manual-values/{id}")
def delete_manual_value(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Delete a manual record and reverse its effect on the balance."""
    row = db.get(ManualSnapshot, id)
    if not row:
        raise HTTPException(404, "Valore manuale non trovato")
    account_id = row.account_id
    was_applied = row.applied_to_balance
    db.delete(row)
    db.flush()
    if was_applied:
        sync_manual_balance(db, account_id)
    db.commit()
    return {"ok": True, "balance_recalculated": was_applied}


@router.post("/api/investments/capital-flow")
def record_capital_flow(body: CapitalFlowInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Deposit/withdrawal on an investment account: recorded AND applied to the balance,
    atomically. Profit/loss stays separate (it is recorded through monthly-change)."""
    account = require_account(db, body.account_id)
    details = db.get(AccountDetails, account.account_id)
    if details.kind not in INVESTMENT_KINDS:
        raise HTTPException(422, "Versamenti e prelievi sono disponibili solo per i conti di investimento")
    label = body.label.strip() or ("Versamento" if body.direction == "in" else "Prelievo")
    signed = body.amount_minor if body.direction == "in" else -body.amount_minor
    if details.balance_mode == "ledger":
        # Ledger accounts derive their balance from movements: record a real movement.
        tx = Transaction(
            account_id=account.account_id,
            provider=account.provider,
            date=body.as_of,
            amount_minor=signed,
            currency=account.currency,
            description=label,
            category="Investimenti e risparmio",
            note=body.notes or None,
            kind="investment",
            excluded_from_spending=True,
            fingerprint=sha256(("manual:" + uuid.uuid4().hex).encode()).hexdigest(),
            source_details=json.dumps({"source": "capital-flow"}, ensure_ascii=False),
            reconciliation_status="manual",
        )
        db.add(tx)
        db.commit()
        return {"mode": "ledger", "transaction_id": tx.id}
    latest, start, flows, net = _investment_base(db, account, details)
    if latest and latest.as_of > body.as_of:
        raise HTTPException(422, "Non puoi registrare un movimento prima dell'ultima valutazione")
    if start is None:
        raise HTTPException(422, "Inserisci prima il valore iniziale del conto")
    new_total = int(start) + net + signed
    flow = ManualSnapshot(
        account_id=account.account_id,
        value_type="capital_in" if body.direction == "in" else "capital_out",
        amount_minor=body.amount_minor,
        as_of=body.as_of,
        label=label,
        notes=body.notes,
        applied_to_balance=False,
    )
    db.add(flow)
    db.flush()
    total = ManualSnapshot(
        account_id=account.account_id,
        value_type="account_total",
        amount_minor=new_total,
        as_of=body.as_of,
        label=label + " · nuovo saldo",
        notes="Calcolato automaticamente da " + label.lower(),
        applied_to_balance=True,
    )
    db.add(total)
    db.flush()
    sync_manual_balance(db, account.account_id)
    details.balance_mode = "manual"
    db.commit()
    return {
        "mode": "manual",
        "flow": snapshot_value(flow),
        "valuation": snapshot_value(total),
        "balance_minor": new_total,
    }


@router.get("/api/investments/flow-gaps")
def investment_flow_gaps(user=Depends(session_auth), db: Session = Depends(get_db)):
    """Capital flows saved in the past as 'informational only' that never moved the balance."""
    out = []
    for account, details in db.execute(
        select(Account, AccountDetails).join(AccountDetails, AccountDetails.account_id == Account.account_id)
    ):
        if details.kind not in INVESTMENT_KINDS or details.balance_mode == "ledger":
            continue
        latest, start, flows, net = _investment_base(db, account, details)
        if not flows or start is None:
            continue
        out.append(
            {
                "account_id": account.account_id,
                "name": details.name,
                "currency": account.currency,
                "current_minor": int(start),
                "after_flows_minor": int(start) + net,
                "net_flows_minor": net,
                "flows": [snapshot_value(f) for f in flows],
            }
        )
    return out


@router.post("/api/investments/{account_id}/apply-flows")
def apply_pending_flows(
    account_id: str, body: ApplyFlowsInput, user=Depends(session_auth), db: Session = Depends(get_db)
):
    """Apply pending capital flows to the balance after explicit confirmation."""
    if not body.confirm:
        raise HTTPException(422, "Conferma esplicita richiesta")
    account = require_account(db, account_id)
    details = db.get(AccountDetails, account_id)
    if details.kind not in INVESTMENT_KINDS or details.balance_mode == "ledger":
        raise HTTPException(422, "Operazione non disponibile per questo conto")
    latest, start, flows, net = _investment_base(db, account, details)
    if not flows or start is None:
        raise HTTPException(422, "Nessun versamento o prelievo da applicare")
    when = max(s.as_of for s in flows)
    if latest and latest.as_of > when:
        when = latest.as_of
    row = ManualSnapshot(
        account_id=account_id,
        value_type="account_total",
        amount_minor=int(start) + net,
        as_of=when,
        label="Versamenti e prelievi applicati",
        notes="Riallineamento esplicito del saldo",
        applied_to_balance=True,
    )
    db.add(row)
    db.flush()
    sync_manual_balance(db, account_id)
    details.balance_mode = "manual"
    db.commit()
    return {"valuation": snapshot_value(row), "balance_minor": int(start) + net}
