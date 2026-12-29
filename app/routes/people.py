"""HTTP endpoints: people."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import Ownership, Person
from app.schemas import PersonInput
from app.security.auth import session_auth

router = APIRouter()


@router.get("/api/people")
def people(user=Depends(session_auth), db: Session = Depends(get_db)):
    """List people."""
    return [
        {"id": p.id, "name": p.name, "color": p.color}
        for p in db.scalars(select(Person).order_by(Person.name))
    ]


@router.post("/api/people")
def add_person(body: PersonInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Create a person. Raises 409 on a duplicate name."""
    person = Person(name=body.name.strip(), color=body.color)
    db.add(person)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Questa persona esiste già")
    return {"id": person.id, "name": person.name, "color": person.color}


@router.patch("/api/people/{id}")
def edit_person(id: int, body: PersonInput, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Rename or recolour a person. Raises 404 or 409."""
    p = db.get(Person, id)
    if not p:
        raise HTTPException(404, "Persona non trovata")
    p.name = body.name.strip()
    p.color = body.color
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Nome già utilizzato")
    return {"id": p.id, "name": p.name, "color": p.color}


@router.delete("/api/people/{id}")
def remove_person(id: int, user=Depends(session_auth), db: Session = Depends(get_db)):
    """Delete a person who owns no account share."""
    p = db.get(Person, id)
    if not p:
        raise HTTPException(404, "Persona non trovata")
    if db.scalar(select(func.count()).select_from(Ownership).where(Ownership.person_id == id)):
        raise HTTPException(409, "Riassegna prima i conti collegati")
    db.delete(p)
    db.commit()
    return {"ok": True}
