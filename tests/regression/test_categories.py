"""Real categorisation and full-registry search regressions with entirely fictional data."""
from helpers import reset_db
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.db.database import Base,engine
from app.services.categories import suggest_category,short_description,normalize,summary_types,CATEGORY_NAMES
from app.main import app

KEY="fake-categorisation-test-key-longer-than-thirtytwo"

@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY",KEY)
    monkeypatch.setenv("WALLET_COOKIE_SECURE","0")
    reset_db(KEY)
    with TestClient(app) as c:
        result=c.post("/api/auth/login",json={"password":KEY})
        assert result.status_code==200,result.text
        c.headers["X-Wallet-CSRF"]=result.json()["csrf"]
        yield c

def account(c,name="ING demo",provider="ING",kind="checking"):
    result=c.post("/api/accounts",json={"name":name,"provider":provider,"kind":kind,
          "currency":"EUR","opening_balance_minor":0,"balance_mode":"ledger"})
    assert result.status_code==200,result.text
    return result.json()["account_id"]

def transaction(c,acc,dt,desc,cents,category=None,kind="ordinary"):
    result=c.post("/api/transactions",json={"account_id":acc,"date":dt,
          "description":desc,"amount_minor":cents,"category":category,"kind":kind})
    assert result.status_code==200,result.text
    return result.json()

@pytest.mark.parametrize("description,expected",[
    ("ESSELUNGA SEDE MILANO","Alimentari"),
    ("CONAD SUPERMERCATO","Alimentari"),
    ("Spesa alimentare","Alimentari"),
    ("PIZZERIA DA LUCA","Ristoranti e bar"),
    ("Ristorante Buono","Ristoranti e bar"),
    ("Netflix.com", "Abbonamenti e digitale"),
    ("APPLE MUSIC","Abbonamenti e digitale"),
    ("FARMACIA CENTRALE","Salute e farmacia"),
    ("VODAFONE TELEFONIA", "Telefonia e Internet"),
    ("ENEL ENERGIA","Bollette e utenze"),
    ("Trenitalia","Trasporti pubblici"),
    ("Q8 CARBURANTE","Trasporti e carburante"),
    ("BOLETTA LUCE E GAS","Bollette e utenze"),
    ("ZALANDO", "Shopping e abbigliamento"),
    ("MEDIAWORLD", "Elettronica"),
    ("RYANAIR","Viaggi e alloggi"),
    ("Rimborso acquisto","Rimborsi"),
    ("STIPENDIO MESE","Stipendio e lavoro"),
    ("INTERESSI SUL SALDO","Interessi e rendimenti"),
    ("LIQUIDAZIONE INTERESSI-COMMISSIONI-SPESE ACCREDITO 0,60% A FRONTE DEL SALDO MENSILE","Interessi e rendimenti"),
    ("GIROCONTO", "Trasferimenti"),
    ("PRELIEVO BANCOMAT","Prelievi e contanti"),
    ("ACQUISTO ETF","Investimenti e risparmio"),
    ("DONAZIONE","Regali e donazioni"),
    ("NEGOZIO SCONOSCIUTO XYZ","Da classificare"),
    ("PAYPAL EUROPE","Da classificare"),
    ("BONIFICO GENERICO","Da classificare"),
])
def test_transaction_category_is_conservative(description,expected):
    assert suggest_category(description)["category"]==expected

def test_short_names_preserve_merchant_and_original():
    assert short_description("Pagamento negozio sintetico di prova")=="Pagamento negozio sintetico di prova"
    assert short_description("LIQUIDAZIONE INTERESSI-COMMISSIONI-SPESE ACCREDITO 0,60% A FRONTE DEL SALDO MENSILE","BBVA")=="Interessi sul saldo · BBVA"
    assert short_description("PAGAMENTO MASTERCARD N. 123456 PRESSO PIZZERIA ROMA").startswith("PIZZERIA ROMA")
    assert summary_types("Saldo iniziale")
    assert summary_types("Saldo fine trimestre")
    assert not summary_types("Accredito interessi sul saldo mensile")
    assert len(CATEGORY_NAMES)>=20

def test_transaction_filters_date_account_search_category_amount_pagination_and_reset(client):
    ing=account(client)
    bbva=account(client,"BBVA demo","BBVA")
    transaction(client,ing,"2026-10-01","ESSSELUNGA", -2200)  # intentionally unknown typo
    transaction(client,ing,"2026-10-02","Conad supermercato",-4400)
    transaction(client,ing,"2026-10-03","Pizzeria Sabato",-3000)
    transaction(client,ing,"2026-10-04","NETFLIX",-1299)
    transaction(client,bbva,"2026-10-02","Conad supermercato",-3800)
    transaction(client,bbva,"2026-10-05","Stipendio mese",150000)
    all_tx=client.get("/api/transactions").json()
    assert all_tx["total"]==6
    assert all_tx["summary_by_currency"]["EUR"]["expenses_minor"]==2200+4400+3000+1299+3800
    assert all_tx["summary_by_currency"]["EUR"]["income_minor"]==150000
    assert client.get("/api/transactions",params={"q":"CONAD"}).json()["total"]==2
    assert client.get("/api/transactions",params={"q":"supermercato"}).json()["total"]==2
    assert client.get("/api/transactions",params={"account_id":ing}).json()["total"]==4
    assert client.get("/api/transactions",params={"category":"Alimentari"}).json()["total"]==2
    assert client.get("/api/transactions",params={"category":"Alimentari","account_id":ing}).json()["total"]==1
    assert client.get("/api/transactions",params={"category":"Alimentari","date_from":"2026-10-03"}).json()["total"]==0
    assert client.get("/api/transactions",params={"date_from":"2026-10-02","date_to":"2026-10-04","direction":"expense"}).json()["total"]==4
    only_big=client.get("/api/transactions",params={"amount_min_minor":4000,"amount_max_minor":6000}).json()
    assert only_big["total"]==1 and only_big["rows"][0]["description"]=="Conad supermercato"
    first=client.get("/api/transactions",params={"limit":2,"offset":0}).json()
    second=client.get("/api/transactions",params={"limit":2,"offset":2}).json()
    assert len(first["rows"])==2 and len(second["rows"])==2
    assert {x["id"] for x in first["rows"]}.isdisjoint({x["id"] for x in second["rows"]})
    assert client.get("/api/transactions",params={"date_from":"2026-10-15","date_to":"2026-10-01"}).status_code==422
    assert client.get("/api/transactions",params={"direction":"evil"}).status_code==422
    assert client.get("/api/transactions").json()["total"]==6
    # Dashboard category stats react to account/time independently of portfolio totals
    results=client.get("/api/analytics",params={"account_ids":ing,"date_from":"2026-10-01",
                                                  "date_to":"2026-10-03"}).json()
    group={r["category"]:r["amount_minor"] for r in results["expenses_by_category_eur"]}
    assert group["Alimentari"]==4400
    assert group["Ristoranti e bar"]==3000
    assert group["Da classificare"]==2200
    category=client.get("/api/analytics",params={"account_ids":ing,"category":"Alimentari"}).json()
    assert category["expense_total_eur_minor"]==4400
    assert client.get("/api/dashboard").json()["total_eur_minor"]==150000-2200-4400-3000-1299-3800

def test_manual_category_rule_teaches_future_same_descriptor_without_overwriting_bank_text(client):
    first=account(client,"BBVA demo","BBVA")
    another=account(client,"ING demo","ING")
    one=transaction(client,first,"2026-10-01","BOTTEGA INES SPA",-1300)
    two=transaction(client,another,"2026-10-02","BOTTEGA INES SPA",-2200)
    assert all(row["category_display"]=="Da classificare"
               for row in client.get("/api/transactions").json()["rows"])
    current=client.patch("/api/transactions/"+str(one["id"]),
       json={"category":"Alimentari","remember_category":True})
    assert current.status_code==200,current.text
    rows=client.get("/api/transactions",params={"category":"Alimentari"}).json()["rows"]
    assert len(rows)==2
    assert all(row["description"]=="BOTTEGA INES SPA" for row in rows)
    assert client.get("/api/transactions/"+str(two["id"])).json()["category_display"]=="Alimentari"
    three=transaction(client,first,"2026-10-04","BOTTEGA INES SPA",-3300)
    assert client.get("/api/transactions",params={"category":"Alimentari"}).json()["total"]==3
    assert client.get("/api/categories").json()["learned_rules_count"]==1
    assert client.get("/api/analytics",params={"category":"Alimentari"}).json()["expense_total_eur_minor"]==6800
    # Adding an opt-in rule does not change stored bank description or original import fingerprint.
    assert client.get("/api/transactions/"+str(three["id"])).json()["description"]=="BOTTEGA INES SPA"

def test_generic_payment_not_learnable_due_to_ambiguous_merchant(client):
    acc=account(client)
    tx=transaction(client,acc,"2026-10-05","PAYPAL EUROPE",-1299)
    res=client.patch(f"/api/transactions/{tx['id']}",json={
        "category":"Alimentari","remember_category":True})
    assert res.status_code==422
    assert client.get("/api/transactions/"+str(tx["id"])).json()["category"] is None
    assert client.get("/api/categories").json()["learned_rules_count"]==0

def test_legacy_summary_invisible_immediately_before_repair(client):
    acc=account(client)
    a=transaction(client,acc,"2026-10-01","Saldo iniziale",500000)
    b=transaction(client,acc,"2026-10-03","Saldo finale",700000)
    normal=transaction(client,acc,"2026-10-02","CONAD",-2000)
    shown=client.get("/api/transactions").json()
    assert shown["total"]==1 and shown["rows"][0]["id"]==normal["id"]
    assert client.get("/api/dashboard").json()["total_eur_minor"]==-2000
    assert client.get("/api/analytics").json()["by_currency"]["EUR"]["expenses_minor"]==2000
