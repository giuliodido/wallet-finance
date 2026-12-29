"""Fills an empty database with fictitious data and writes the sample statements."""

import argparse
import csv
import json
import secrets
import uuid
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path

from openpyxl import Workbook
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
from sqlalchemy import func, select

from app.db.database import Account, SessionLocal, Transaction
from app.db.models import AccountDetails, Deposit, Holding, MovementLink, Ownership, Person, init_wallet
from app.security.credentials import credentials, update_password

SAMPLES_DIR = Path(__file__).resolve().parent / "sample_statements"
HEADERS = ("Data", "Descrizione", "Importo", "Valuta")

# Amounts are integer cents. Each file covers a different month so the three never overlap.
SAMPLE_ROWS = {
    "estratto_demo.csv": [
        (date(2025, 1, 2), "Stipendio Azienda Esempio Srl", 215000),
        (date(2025, 1, 3), "Affitto appartamento demo", -75000),
        (date(2025, 1, 8), "Supermercato Fittizio", -6420),
        (date(2025, 1, 12), "Netflix abbonamento", -1399),
        (date(2025, 1, 20), "Farmacia Immaginaria", -2350),
    ],
    "estratto_demo.xlsx": [
        (date(2025, 2, 2), "Stipendio Azienda Esempio Srl", 215000),
        (date(2025, 2, 3), "Affitto appartamento demo", -75000),
        (date(2025, 2, 9), "Pizzeria Inventata", -3200),
        (date(2025, 2, 14), "Bolletta energia elettrica demo", -8890),
    ],
    "estratto_demo.pdf": [
        (date(2025, 3, 2), "Stipendio Azienda Esempio Srl", 215000),
        (date(2025, 3, 3), "Affitto appartamento demo", -75000),
        (date(2025, 3, 11), "Trenitalia biglietto demo", -4590),
        (date(2025, 3, 18), "Spotify abbonamento", -1099),
    ],
}


def _amount(cents: int) -> str:
    return f"{'-' if cents < 0 else ''}{abs(cents) // 100},{abs(cents) % 100:02d}"


def _table(name: str) -> list[list[str]]:
    rows = [[d.strftime("%d/%m/%Y"), text, _amount(cents), "EUR"] for d, text, cents in SAMPLE_ROWS[name]]
    return [list(HEADERS), *rows]


def write_samples(directory: Path = SAMPLES_DIR) -> None:
    """Write the synthetic CSV, XLSX and PDF statements into directory."""
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / "estratto_demo.csv", "w", newline="", encoding="utf-8") as handle:
        csv.writer(handle, delimiter=";").writerows(_table("estratto_demo.csv"))

    book = Workbook()
    for row in _table("estratto_demo.xlsx"):
        book.active.append(row)
    book.save(directory / "estratto_demo.xlsx")

    grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, "black")])
    document = SimpleDocTemplate(str(directory / "estratto_demo.pdf"), pagesize=A4, invariant=1)
    document.build(
        [
            Paragraph("Estratto conto dimostrativo - dati inventati", getSampleStyleSheet()["Title"]),
            Table(_table("estratto_demo.pdf"), style=grid),
        ]
    )


def _movement(account: Account, when: date, text: str, cents: int, kind: str = "ordinary") -> Transaction:
    return Transaction(
        account_id=account.account_id,
        provider=account.provider,
        date=when,
        amount_minor=cents,
        currency=account.currency,
        description=text,
        kind=kind,
        excluded_from_spending=kind != "ordinary",
        fingerprint=sha256(uuid.uuid4().bytes).hexdigest(),
        source_details=json.dumps({"source": "demo"}),
        reconciliation_status="manual",
    )


def _account(db, ident, name, provider, kind, opening, mode="ledger", manual=None) -> Account:
    account = Account(account_id=ident, provider=provider, currency="EUR", opening_balance_minor=opening)
    db.add(account)
    db.add(
        AccountDetails(account_id=ident, name=name, kind=kind, balance_mode=mode, manual_balance_minor=manual)
    )
    db.flush()
    return account


def seed_database(db) -> None:
    """Populate an empty database with fictitious people, accounts and movements."""
    people = [Person(name="Alex Demo", color="#218d6f"), Person(name="Sam Demo", color="#8f9bd1")]
    db.add_all(people)
    main = _account(db, "demo-main", "Conto principale", "Banca Demo", "checking", 250000)
    savings = _account(db, "demo-savings", "Risparmi", "Banca Esempio", "savings", 800000)
    cash = _account(db, "demo-cash", "Contanti", "Portafoglio", "cash", 12000)
    broker = _account(db, "demo-broker", "Investimenti", "Broker Fittizio", "brokerage", 0, "holdings")
    for account in (main, savings, cash, broker):
        shares = [(people[0], 50), (people[1], 50)] if account is main else [(people[0], 100)]
        db.add_all(
            Ownership(account_id=account.account_id, person_id=p.id, share_percent=s) for p, s in shares
        )

    today = date.today()
    monthly = (
        (1, "Stipendio Azienda Esempio Srl", 215000),
        (2, "Affitto appartamento demo", -75000),
        (5, "Netflix abbonamento", -1399),
        (6, "Spotify abbonamento", -1099),
        (7, "Supermercato Fittizio", -8735),
        (10, "Bolletta energia elettrica demo", -7640),
        (15, "Pizzeria Inventata", -3850),
        (19, "Supermercato Fittizio", -6210),
        (23, "Distributore carburante demo", -5500),
    )
    first = today.replace(day=1)
    for _ in range(6):
        for day, text, cents in monthly:
            when = first.replace(day=day)
            if when <= today:
                db.add(_movement(main, when, text, cents))
        out = _movement(main, first, "Giroconto verso risparmi", -20000, "transfer")
        back = _movement(savings, first, "Giroconto da conto principale", 20000, "transfer")
        db.add_all([out, back])
        db.flush()
        db.add(MovementLink(left_tx_id=out.id, right_tx_id=back.id, kind="transfer"))
        first = (first - timedelta(days=1)).replace(day=1)
    db.add(_movement(cash, today.replace(day=1), "Bar della Stazione demo", -450))
    db.add(
        Deposit(
            account_id=savings.account_id,
            label="Vincolo dimostrativo 12 mesi",
            principal_minor=500000,
            annual_rate_percent=2.5,
            start_date=today - timedelta(days=90),
            maturity_date=today + timedelta(days=275),
        )
    )
    db.add(
        Holding(
            account_id=broker.account_id,
            symbol="DEMO",
            name="ETF azionario fittizio",
            asset_type="etf",
            currency="EUR",
            quantity="42",
            unit_price="98.40",
            cost_minor=380000,
            price_date=today,
        )
    )
    db.commit()


def main() -> None:
    """Generate the sample statements and, unless --samples-only, the demo data."""
    parser = argparse.ArgumentParser(description="Create demo data and sample statements")
    parser.add_argument("--samples-only", action="store_true", help="only regenerate sample_statements/")
    args = parser.parse_args()
    write_samples()
    print(f"File di esempio in {SAMPLES_DIR.name}/")
    if args.samples_only:
        return
    init_wallet()
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(Account)):
            print("Il database contiene già dei conti: nessuna modifica.")
            return
        seed_database(db)
        if credentials(db):
            print("Dati demo creati. La password esistente resta invariata.")
            return
        password = secrets.token_urlsafe(18)
        update_password(db, password)
    print("Dati demo creati. Password di accesso, mostrata solo ora:")
    print(f"    {password}")


if __name__ == "__main__":
    main()
