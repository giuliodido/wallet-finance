"""Capital flows, 'apply to similar' with undo, and data-safety guards (fictional data only)."""
from helpers import reset_db
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.database import Base, engine
from app.main import app

KEY = "test-secret-key-is-at-least-thirty-two-chars"
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY", KEY)
    monkeypatch.setenv("WALLET_COOKIE_SECURE", "0")
    reset_db(KEY)
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"password": KEY})
        assert r.status_code == 200, r.text
        c.headers["X-Wallet-CSRF"] = r.json()["csrf"]
        yield c


def account(client, kind="brokerage", mode="manual", opening=100000, name="IC Markets"):
    r = client.post("/api/accounts", json={"name": name, "provider": name, "kind": kind,
        "currency": "EUR", "balance_mode": mode, "opening_balance_minor": opening,
        "manual_balance_minor": opening if mode == "manual" else None})
    assert r.status_code == 200, r.text
    return r.json()["account_id"]


def balance(client, account_id):
    return next(a for a in client.get("/api/accounts").json() if a["account_id"] == account_id)["balance_minor"]


def flow(client, acc, direction, amount, day):
    return client.post("/api/investments/capital-flow", json={
        "account_id": acc, "direction": direction, "amount_minor": amount, "as_of": day})


def test_deposit_and_withdrawal_move_the_balance(client):
    acc = account(client)
    assert flow(client, acc, "in", 50000, "2026-10-01").status_code == 200
    assert balance(client, acc) == 150000
    assert flow(client, acc, "out", 20000, "2026-10-05").status_code == 200
    assert balance(client, acc) == 130000
    assert client.get("/api/dashboard").json()["total_eur_minor"] == 130000
    # performance is untouched by flows: no phantom profit
    ov = client.get("/api/investments/overview").json()[0]
    assert ov["profit_ex_flows_minor"] == 0
    # a market gain is still recorded separately
    g = client.post("/api/investments/monthly-change", json={
        "account_id": acc, "amount_minor": 7000, "as_of": "2026-10-10"})
    assert g.status_code == 200, g.text
    assert balance(client, acc) == 137000
    ov = client.get("/api/investments/overview").json()[0]
    assert ov["profit_ex_flows_minor"] == 7000


def test_flow_validation(client):
    acc = account(client)
    assert flow(client, acc, "in", 0, "2026-10-01").status_code == 422
    assert flow(client, acc, "in", -5, "2026-10-01").status_code == 422
    assert client.post("/api/investments/capital-flow", json={
        "account_id": acc, "direction": "sideways", "amount_minor": 5, "as_of": "2026-10-01"}).status_code == 422
    assert flow(client, acc, "in", 100, "2026-10-10").status_code == 200
    assert flow(client, acc, "in", 100, "2026-10-01").status_code == 422  # before latest valuation
    bank = account(client, kind="checking", mode="ledger", name="Bank")
    assert flow(client, bank, "in", 100, "2026-10-01").status_code == 422


def test_ledger_investment_flow_creates_movement(client):
    acc = account(client, mode="ledger", opening=0, name="Broker L")
    assert flow(client, acc, "in", 30000, "2026-10-01").json()["mode"] == "ledger"
    assert flow(client, acc, "out", 10000, "2026-10-02").status_code == 200
    assert balance(client, acc) == 20000


def test_legacy_informational_flows_need_explicit_confirmation(client):
    acc = account(client, opening=100000)
    client.post("/api/manual-values", json={"account_id": acc, "value_type": "account_total",
        "label": "t", "amount_minor": 100000, "as_of": "2026-09-01", "apply_to_total": True})
    client.post("/api/manual-values", json={"account_id": acc, "value_type": "capital_in",
        "label": "Versamento", "amount_minor": 40000, "as_of": "2026-09-10"})
    assert balance(client, acc) == 100000  # legacy behaviour: informational only
    gap = client.get("/api/investments/flow-gaps").json()[0]
    assert gap["net_flows_minor"] == 40000 and gap["after_flows_minor"] == 140000
    assert client.post(f"/api/investments/{acc}/apply-flows", json={"confirm": False}).status_code == 422
    assert balance(client, acc) == 100000
    assert client.post(f"/api/investments/{acc}/apply-flows", json={"confirm": True}).status_code == 200
    assert balance(client, acc) == 140000
    assert client.get("/api/investments/flow-gaps").json() == []


def tx(client, acc, desc, amount=-1000, day="2026-10-01", category=None):
    r = client.post("/api/transactions", json={"account_id": acc, "date": day,
        "amount_minor": amount, "description": desc, "category": category})
    assert r.status_code == 200, r.text
    return r.json()["id"]


ESSE = "Pagamento Mastercard n. {n} presso BOTTEGA DEL CORSO data operazione {d}"


def setup_similar(client):
    bank = account(client, kind="checking", mode="ledger", name="ING")
    ids = [tx(client, bank, ESSE.format(n=1000 + i, d=f"0{i+1}/10/2026"), -1000 - i, f"2026-10-0{i+1}") for i in range(4)]
    other = tx(client, bank, "Pagamento Mastercard n. 5555 presso LIDL ITALIA data operazione 05/10/2026")
    return bank, ids, other


def body(field="category", value="Alimentari", **kw):
    return {"field": field, "value": value, **kw}


def test_similar_preview_apply_and_undo_category(client):
    bank, ids, other = setup_similar(client)
    client.patch(f"/api/transactions/{ids[0]}", json={"category": "Alimentari"})
    # one sibling already has a manual, different category
    client.patch(f"/api/transactions/{ids[1]}", json={"category": "Regali e donazioni"})
    p = client.post(f"/api/transactions/{ids[0]}/similar-preview", json=body()).json()
    assert p["will_change"] == 2 and p["skipped_manual"] == 1 and not p["generic"]
    before = {i: client.get(f"/api/transactions/{i}").json() for i in ids + [other]}
    a = client.post(f"/api/transactions/{ids[0]}/similar-apply", json=body(exclude_ids=[ids[3]]))
    assert a.status_code == 200, a.text
    assert a.json()["updated"] == 1 and a.json()["rule_saved"]
    after = {i: client.get(f"/api/transactions/{i}").json() for i in ids + [other]}
    assert after[ids[2]]["category"] == "Alimentari"
    assert after[ids[3]]["category"] is None                      # excluded by the user
    assert after[ids[1]]["category"] == "Regali e donazioni"      # manual choice respected
    assert after[other]["category"] is None                       # different merchant untouched
    for i in ids + [other]:                                       # money data never touched
        for f in ("amount_minor", "date", "description"):
            assert after[i][f] == before[i][f]
    # the saved rule classifies a brand-new, never-seen movement of the same merchant
    new = tx(client, bank, ESSE.format(n=9999, d="20/10/2026"), -555, "2026-10-20")
    assert client.get(f"/api/transactions/{new}").json()["category_display"] == "Alimentari"
    undo = client.post(f"/api/bulk-edits/{a.json()['batch_id']}/undo")
    assert undo.json()["restored"] == 1
    assert client.get(f"/api/transactions/{ids[2]}").json()["category"] is None
    assert client.get(f"/api/transactions/{new}").json()["category_display"] != "Alimentari"
    assert client.post(f"/api/bulk-edits/{a.json()['batch_id']}/undo").status_code == 409


def test_similar_name_and_undo_keeps_later_changes(client):
    bank, ids, other = setup_similar(client)
    client.put(f"/api/transactions/{ids[0]}/display-name", json={"display_name": "Bottega"})
    a = client.post(f"/api/transactions/{ids[0]}/similar-apply", json=body("name", "Bottega")).json()
    assert a["updated"] == 3
    assert client.get(f"/api/transactions/{ids[2]}").json()["display_description"] == "Bottega"
    client.put(f"/api/transactions/{ids[2]}/display-name", json={"display_name": "Spesa grande"})
    u = client.post(f"/api/bulk-edits/{a['batch_id']}/undo").json()
    assert u["kept_because_changed_again"] == 1 and u["restored"] == 2
    assert client.get(f"/api/transactions/{ids[2]}").json()["display_description"] == "Spesa grande"
    assert client.get(f"/api/transactions/{ids[1]}").json()["user_label"] is None
    assert client.get("/api/bulk-edits").json()[0]["undone"] is True


def test_generic_descriptions_never_match_widely(client):
    bank = account(client, kind="checking", mode="ledger", name="ING")
    a = tx(client, bank, "Bonifico")
    tx(client, bank, "Bonifico", -2000, "2026-10-02")
    p = client.post(f"/api/transactions/{a}/similar-preview", json=body()).json()
    assert p["generic"] and p["will_change"] == 0


def test_editing_category_keeps_paypal_link_status(client):
    bank = account(client, kind="checking", mode="ledger", name="ING")
    paypal = client.post("/api/accounts", json={"name": "PayPal", "provider": "PayPal", "kind": "paypal",
        "currency": "EUR", "balance_mode": "ledger"}).json()["account_id"]
    left = tx(client, paypal, "Negozio Rossi", -2490)
    right = tx(client, bank, "PayPal Europe Negozio Rossi", -2490)
    assert client.post("/api/links", json={"left_tx_id": left, "right_tx_id": right, "kind": "paypal_mirror"}).status_code == 200
    client.patch(f"/api/transactions/{right}", json={"category": "Shopping e abbigliamento"})
    assert client.get(f"/api/transactions/{right}").json()["reconciliation_status"] == "linked_paypal"


def test_importing_database_in_tests_is_pinned_to_a_temporary_file():
    from app.db.database import DATABASE_URL, DATA_DIR
    assert str(DATA_DIR / "wallet.sqlite3") not in DATABASE_URL


def test_guard_refuses_real_database_under_pytest(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "WALLET_DATABASE_URL"}
    env["WALLET_PYTEST_ACTIVE"] = "1"
    out = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import app.db.database",
                          str(ROOT)], capture_output=True, text=True, cwd=tmp_path, env=env)
    assert out.returncode != 0 and "Refusing to run tests" in out.stderr


def test_opening_equal_to_deposits_is_not_double_counted(client=None):
    """Opening equals the sum of deposits while an earlier zero valuation exists."""
    import datetime as dt
    from sqlalchemy import select
    from app.db.database import SessionLocal,Account
    from app.db.models import AccountDetails,ManualSnapshot
    from app.services import ledger as w
    with SessionLocal() as db:
        a=Account(account_id="t-sab",provider="IC",currency="EUR",opening_balance_minor=7000000)
        db.add(a);db.add(AccountDetails(account_id="t-sab",name="Forex demo",kind="forex",balance_mode="manual",manual_balance_minor=3000000))
        def snap(t,v,d):db.add(ManualSnapshot(account_id="t-sab",value_type=t,amount_minor=v,as_of=dt.date.fromisoformat(d),label=t,notes="",applied_to_balance=t=="account_total"))
        snap("account_total",0,"2026-01-01")
        for v,d in [(1000000,"2026-01-20"),(2000000,"2026-03-12"),(3000000,"2026-05-19"),(1000000,"2026-05-23")]:snap("capital_in",v,d)
        snap("capital_out",5000000,"2026-09-25");snap("account_total",3000000,"2026-11-17")
        db.commit()
        row=[r for r in w.investment_account_overview(db) if r["account_id"]=="t-sab"][0]
        assert row["initial_minor"]==0 and row["profit_ex_flows_minor"]==1000000
