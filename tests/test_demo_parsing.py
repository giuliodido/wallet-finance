"""The shipped sample statements import correctly and balances add up."""

import pytest
from fastapi.testclient import TestClient
from helpers import PASSWORD, reset_db

import seed_demo
from app.db.database import SessionLocal
from app.main import app

OPENING = 100_000


@pytest.fixture()
def client():
    reset_db()
    with TestClient(app) as c:
        c.headers["X-Wallet-CSRF"] = c.post("/api/auth/login", json={"password": PASSWORD}).json()["csrf"]
        yield c


def make_account(client):
    body = {"name": "Demo", "provider": "Banca Demo", "opening_balance_minor": OPENING}
    return client.post("/api/accounts", json=body).json()["account_id"]


def import_file(client, account, name):
    path = seed_demo.SAMPLES_DIR / name
    preview = client.post(
        "/api/imports/preview", data={"account_id": account}, files={"file": (name, path.read_bytes())}
    )
    assert preview.status_code == 200, preview.text
    confirm = client.post(f"/api/imports/{preview.json()['id']}/confirm", json={})
    assert confirm.status_code == 200, confirm.text
    return confirm.json()


def balance(client, account):
    return next(a for a in client.get("/api/accounts").json() if a["account_id"] == account)["balance_minor"]


@pytest.mark.parametrize("name", list(seed_demo.SAMPLE_ROWS))
def test_sample_parses_every_row_and_updates_balance(client, name):
    account = make_account(client)
    expected = seed_demo.SAMPLE_ROWS[name]
    assert import_file(client, account, name)["inserted"] == len(expected)
    assert balance(client, account) == OPENING + sum(cents for *_, cents in expected)
    stored = client.get(f"/api/transactions?account_id={account}").json()["rows"]
    assert sorted((r["date"], r["description"], r["amount_minor"]) for r in stored) == sorted(
        (d.isoformat(), text, cents) for d, text, cents in expected
    )


def test_all_samples_together_and_reimport_is_idempotent(client):
    account = make_account(client)
    for name in seed_demo.SAMPLE_ROWS:
        import_file(client, account, name)
    total = OPENING + sum(c for rows in seed_demo.SAMPLE_ROWS.values() for *_, c in rows)
    assert balance(client, account) == total
    for name in seed_demo.SAMPLE_ROWS:
        import_file(client, account, name)
    assert balance(client, account) == total


def test_seeded_database_is_consistent():
    reset_db()
    with SessionLocal() as db:
        seed_demo.seed_database(db)
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"password": PASSWORD})
        dashboard = c.get("/api/dashboard").json()
        assert dashboard["complete"], dashboard["issues"]
        assert dashboard["total_eur_minor"] > 0
        assert c.get("/api/analytics").json()["expense_total_eur_minor"] > 0
