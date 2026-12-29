"""HTTP endpoints: assets."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import Account, get_db
from app.db.models import AccountDetails, Deposit, FxRate, Holding
from app.schemas import DepositInput, FxInput, HoldingInput
from app.security.auth import session_auth
from app.services.ledger import ASSETS, decimal_pos, deposit_views, holding_views, require_account

router = APIRouter()


@router.put("/api/deposits/{id}")
def update_deposit(id: int, body: DepositInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Update a term deposit. Raises 404 or 422."""
    p = db.get(Deposit, id)
    if not p:
        raise HTTPException(404, "Deposito non trovato")
    require_account(db, body.account_id)
    if body.maturity_date <= body.start_date:
        raise HTTPException(422, "Scadenza successiva all'apertura")
    for k, v in body.model_dump(exclude={"new_bank"}).items():
        setattr(p, k, v)
    db.commit()
    return {"id": p.id}


@router.get("/api/deposits")
def deposits(user=Depends(session_auth), db: Session = Depends(get_db)):
    """List term deposits with accrued values."""
    return deposit_views(db)


@router.post("/api/deposits")
def add_deposit(body: DepositInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Create a term deposit, optionally with a new account."""
    if body.maturity_date <= body.start_date:
        raise HTTPException(422, "Scadenza successiva all'apertura")
    new_account = None
    if body.account_id == "__new__":
        bank = (body.new_bank or "").strip()
        if not bank:
            raise HTTPException(422, "Inserisci la banca del conto deposito")
        ident = "acc-" + uuid.uuid4().hex[:16]
        new_account = Account(
            account_id=ident,
            provider=bank,
            currency="EUR",
            is_virtual=False,
            opening_balance_minor=body.principal_minor,
        )
        details = AccountDetails(
            account_id=ident,
            name=bank,
            kind="deposit",
            balance_mode="manual",
            manual_balance_minor=body.principal_minor,
            included=True,
        )
        db.add_all([new_account, details])
        target_id = ident
    else:
        acc = require_account(db, body.account_id)
        if acc.currency not in {"EUR", "USD", "GBP", "CHF"}:
            raise HTTPException(422, "Controlla prima la valuta del deposito")
        target_id = acc.account_id
    payload = body.model_dump(exclude={"new_bank", "account_id"})
    dep = Deposit(account_id=target_id, **payload)
    db.add(dep)
    db.commit()
    return {"id": dep.id, "account_id": target_id}


@router.delete("/api/deposits/{id}")
def remove_deposit(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Delete a term deposit. Raises 404."""
    d = db.get(Deposit, id)
    if not d:
        raise HTTPException(404, "Deposito non trovato")
    db.delete(d)
    db.commit()
    return {"ok": True}


@router.put("/api/holdings/{id}")
def update_holding(id: int, body: HoldingInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Update an investment position. Raises 404 or 422."""
    p = db.get(Holding, id)
    if not p:
        raise HTTPException(404, "Posizione non trovata")
    require_account(db, body.account_id)
    if body.asset_type not in ASSETS:
        raise HTTPException(422, "Invalid asset type")
    decimal_pos(body.quantity)
    if body.price_per_unit is not None:
        decimal_pos(body.price_per_unit)
    for k, v in body.model_dump(exclude={"price_per_unit"}).items():
        setattr(p, k, v)
    p.unit_price = body.price_per_unit
    db.commit()
    return {"id": p.id}


@router.get("/api/holdings")
def holdings(user=Depends(session_auth), db: Session = Depends(get_db)):
    """List investment positions with valuations."""
    return holding_views(db)


@router.post("/api/holdings")
def add_holding(body: HoldingInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Create an investment position. Raises 422 on invalid asset type or numbers."""
    require_account(db, body.account_id)
    if body.asset_type not in ASSETS:
        raise HTTPException(422, "Invalid asset type")
    decimal_pos(body.quantity)
    if body.price_per_unit is not None:
        decimal_pos(body.price_per_unit)
    p = Holding(
        account_id=body.account_id,
        symbol=body.symbol,
        name=body.name,
        asset_type=body.asset_type,
        currency=body.currency,
        quantity=body.quantity,
        cost_minor=body.cost_minor,
        unit_price=body.price_per_unit,
        price_date=body.price_date,
        notes=body.notes,
    )
    db.add(p)
    db.commit()
    return {"id": p.id}


@router.delete("/api/holdings/{id}")
def remove_holding(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Delete an investment position. Raises 404."""
    p = db.get(Holding, id)
    if not p:
        raise HTTPException(404, "Posizione non trovata")
    db.delete(p)
    db.commit()
    return {"ok": True}


@router.get("/api/fx")
def fx_rates(user=Depends(session_auth), db: Session = Depends(get_db)):
    """List exchange rates, with EUR fixed at 1."""
    return [{"code": "EUR", "eur_per_unit": "1", "as_of": None}] + [
        {"code": x.code, "eur_per_unit": x.eur_per_unit, "as_of": x.as_of.isoformat()}
        for x in db.scalars(select(FxRate))
    ]


@router.put("/api/fx")
def set_fx(body: FxInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Create or update an exchange rate. Raises 422 if the rate is zero."""
    value = decimal_pos(body.eur_per_unit)
    if value == 0:
        raise HTTPException(422, "Cambio deve essere positivo")
    x = db.get(FxRate, body.code)
    if x:
        x.eur_per_unit = body.eur_per_unit
        x.as_of = body.as_of
    else:
        db.add(FxRate(code=body.code, eur_per_unit=body.eur_per_unit, as_of=body.as_of))
    db.commit()
    return {"ok": True}
