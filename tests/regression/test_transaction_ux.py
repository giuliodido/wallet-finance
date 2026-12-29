"""Browser-facing finance and UX regression with fictional records only."""
from helpers import reset_db
import pytest
from fastapi.testclient import TestClient
from app.db.database import Base,engine
from app.main import app

KEY="test-transaction-ux-secret-greater-than-32-characters"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY",KEY)
    reset_db(KEY)
    with TestClient(app) as c:
        login=c.post("/api/auth/login",json={"password":KEY})
        assert login.status_code==200,login.text
        c.headers["X-Wallet-CSRF"]=login.json()["csrf"]
        yield c


def acc(c,provider="BBVA"):
    r=c.post("/api/accounts",json={"name":provider+" Fittizio",
         "provider":provider,"currency":"EUR","kind":"checking",
         "balance_mode":"ledger","opening_balance_minor":100000})
    assert r.status_code==200,r.text
    return r.json()["account_id"]


def tx(c,aid,description,amount,date="2026-10-10"):
    r=c.post("/api/transactions",json={"account_id":aid,"date":date,"amount_minor":amount,
       "description":description,"kind":"ordinary"})
    assert r.status_code==200,r.text
    return r.json()["id"]


def test_short_alias_is_editable_without_mutating_bank_records(client):
    a=acc(client)
    original="PAGAMENTO CARTA MASTERCARD OPERAZIONE N 908800 PRESSO PASTICCERIA FINTA DATA CONTABILE 14/10/2026"
    id=tx(client,a,original,-765)
    set_name=client.put(f"/api/transactions/{id}/display-name",json={"display_name":"  Pasticceria  Finta  "})
    assert set_name.status_code==200,set_name.text
    one=client.get(f"/api/transactions/{id}").json()
    assert one["display_description"]=="Pasticceria Finta"
    assert one["description"]==original
    assert one["raw"]["source"]=="manual"
    assert client.get("/api/transactions").json()["rows"][0]["display_description"]=="Pasticceria Finta"
    assert client.get("/api/transactions",params={"q":"Pasticceria Finta"}).json()["total"]==1
    assert client.get("/api/transactions",params={"q":"908800"}).json()["total"]==1
    removed=client.put(f"/api/transactions/{id}/display-name",json={"display_name":""})
    assert removed.status_code==200
    assert client.get(f"/api/transactions/{id}").json()["user_label"] is None
    assert client.get(f"/api/transactions/{id}").json()["description"]==original


def test_descriptive_categories_filter_dates_account_and_reset_semantics(client):
    a=acc(client,"ING")
    b=acc(client,"BBVA")
    tx(client,a,"Supermercato Conad Milano",-1500,"2026-09-10")
    tx(client,a,"Fastweb internet casa",-2700,"2026-10-10")
    tx(client,a,"Liquidazione interessi saldo mensile",35,"2026-10-11")
    tx(client,b,"Supermercato Lidl",-900,"2026-10-10")
    tx(client,b,"Mediaworld cellulare",-15000,"2026-10-12")
    tx(client,b,"Ristorante Pizzeria Nuova",-5200,"2026-10-13")
    all_rows=client.get("/api/transactions").json()
    assert all_rows["total"]==6
    assert client.get("/api/transactions",params={"category":"Alimentari"}).json()["total"]==2
    only_ing=client.get("/api/transactions",params={"account_id":a,"category":"Alimentari"}).json()
    assert only_ing["total"]==1
    assert only_ing["expenses_by_category"]["EUR"]["Alimentari"]==1500
    only_bbva=client.get("/api/transactions",params={"account_id":b,"category":"Alimentari"}).json()
    assert only_bbva["total"]==1
    assert only_bbva["expenses_by_category"]["EUR"]["Alimentari"]==900
    october=client.get("/api/transactions",params={"date_from":"2026-10-01",
                                                   "date_to":"2026-10-31","direction":"expense"}).json()
    assert october["total"]==4
    internet=client.get("/api/transactions",params={"q":"fastweb"}).json()
    assert internet["total"]==1
    assert internet["rows"][0]["category_display"]=="Telefonia e Internet"
    # Browser reset of filters sends no parameters, returning all six.
    assert client.get("/api/transactions",params={}).json()["total"]==6
    assert client.get("/api/analytics",params={
        "account_ids":a,"category":"Alimentari"}).json()["by_currency"]["EUR"]["expenses_minor"]==1500


def test_ambiguous_unknown_merchants_are_not_falsely_classified(client):
    aid=acc(client)
    id=tx(client,aid,"PAGAMENTO POS MERCHANT IGNOTO 3381029",-2000)
    payload=client.get(f"/api/transactions/{id}").json()
    assert payload["category_display"]=="Da classificare"
    result=client.patch(f"/api/transactions/{id}",json={
        "category":"Ristoranti e bar","remember_category":True})
    assert result.status_code==200,result.text
    assert client.get(f"/api/transactions/{id}").json()["category_display"]=="Ristoranti e bar"


def test_short_name_length_auth_and_status_codes(client):
    aid=acc(client)
    id=tx(client,aid,"Esercente originale",-50)
    assert client.put(f"/api/transactions/{id}/display-name",json={
        "display_name":"X"*121}).status_code==422
    assert client.put("/api/transactions/999999/display-name",json={
        "display_name":"Test"}).status_code==404
    assert client.get(f"/api/transactions/{id}").json()["display_description"]=="Esercente originale"
    with TestClient(app) as unauthorized:
        assert unauthorized.put(f"/api/transactions/{id}/display-name",json={
            "display_name":"Malicious"}).status_code==401


def test_unmodified_bank_balance_summaries_do_not_change_spending(client):
    aid=acc(client,"ING")
    tx(client,aid,"Saldo iniziale",100000)
    tx(client,aid,"Saldo finale",200000)
    tx(client,aid,"Pagamento reale supermercato",-3000)
    result=client.get("/api/transactions").json()
    assert result["total"]==1
    assert result["rows"][0]["amount_minor"]==-3000
    assert client.get("/api/dashboard").json()["total_eur_minor"]==97000
    assert client.get("/api/analytics").json()["by_currency"]["EUR"]["expenses_minor"]==3000
