"""End-to-end API tests using fictional values only."""
from helpers import reset_db
import io
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.db.database import Base, engine
from app.main import app

KEY = "test-secret-key-is-at-least-thirty-two-chars"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY", KEY)
    monkeypatch.setenv("WALLET_COOKIE_SECURE", "0")
    reset_db(KEY)
    with TestClient(app) as c:
        response = c.post("/api/auth/login", json={"password": KEY})
        assert response.status_code == 200, response.text
        c.headers["X-Wallet-CSRF"] = response.json()["csrf"]
        yield c


def new_account(client, name="ING", kind="checking", opening=100000, currency="EUR"):
    r = client.post("/api/accounts", json={
        "name":name,"provider":name,"kind":kind,"currency":currency,
        "balance_mode":"ledger",
        **({} if kind in {"paypal","amex"} else {"opening_balance_minor":opening})
    })
    assert r.status_code == 200, r.text
    return r.json()["account_id"]


def test_auth_required_and_csrf(client):
    with TestClient(app) as stranger:
        assert stranger.get("/api/dashboard").status_code == 401
        assert stranger.post("/api/accounts", json={"name":"x","provider":"y"}).status_code == 401
        assert stranger.post("/api/auth/login", json={"password":"wrong"}).status_code == 401
        res = stranger.post("/api/auth/login", json={"password":KEY})
        assert res.status_code == 200
        assert stranger.post("/api/accounts",json={"name":"x","provider":"y"}).status_code == 403
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_household_ownership_and_balances(client):
    a=new_account(client)
    ids=[]
    for name in ("Alex","Sam","Kim"):
        r=client.post("/api/people",json={"name":name})
        assert r.status_code==200, r.text
        ids.append(r.json()["id"])
    resp=client.put("/api/accounts/"+a+"/owners",json={"owners":[{"person_id":ids[0],"share_percent":50},{"person_id":ids[1],"share_percent":50}]})
    assert resp.status_code == 200, resp.text
    dashboard=client.get("/api/dashboard").json()
    assert dashboard["total_eur_minor"] == 100000
    person=client.get("/api/dashboard",params={"person_ids":str(ids[0])}).json()
    assert person["total_eur_minor"] == 50000
    illegal=client.put("/api/accounts/"+a+"/owners",json={"owners":[{"person_id":ids[0],"share_percent":90}]})
    assert illegal.status_code == 422


def test_import_idempotence_partial_overlap_and_notes(client):
    a=new_account(client)
    statement="Data;Descrizione;Importo\n13/10/2026;PAYPAL EUROPE;-24,90\n12/10/2026;Stipendio;1500,00\n"
    response=client.post("/api/imports/preview",data={"account_id":a},files={"file":("ing.csv",statement.encode(),"text/csv")})
    assert response.status_code==200,response.text
    batch=response.json()
    assert batch["counts"]["new"] == 2
    confirmed=client.post(f"/api/imports/{batch['id']}/confirm",json={})
    assert confirmed.status_code==200,confirmed.text
    assert confirmed.json()["inserted"] == 2
    overlap="Data;Descrizione;Importo\n13/10/2026;PAYPAL EUROPE;-24,90\n11/10/2026;Farmacia;-9,70\n"
    r=client.post("/api/imports/preview",data={"account_id":a},files={"file":("overlap.csv",overlap.encode(),"text/csv")})
    assert r.status_code == 200,r.text
    assert r.json()["counts"]["new"]==1
    assert r.json()["counts"]["duplicate"]==1
    done=client.post(f"/api/imports/{r.json()['id']}/confirm",json={})
    assert done.json()["inserted"]==1
    again=client.post("/api/imports/preview",data={"account_id":a},files={"file":("ing.csv",statement.encode(),"text/csv")})
    assert again.json()["counts"].get("new",0)==0
    txs=client.get("/api/transactions").json()
    assert txs["total"]==3
    tid=txs["rows"][0]["id"]
    assert client.patch(f"/api/transactions/{tid}",json={"note":"Ricevuta verificata", "category":"Casa"}).status_code==200
    assert client.post(f"/api/transactions/{tid}/comments",json={"body":"Controllato su ricevuta"}).status_code==200
    assert len(client.get(f"/api/transactions/{tid}/comments").json())==1
    latest=client.get("/api/dashboard").json()
    assert latest["total_eur_minor"]==100000-2490+150000-970


def test_import_ambiguous_duplicate_is_review_not_auto_added(client):
    a=new_account(client)
    ambiguous="Data;Descrizione;Importo\n13/10/2026;Caffe;-3,50\n13/10/2026;Caffe;-3,50\n"
    r=client.post("/api/imports/preview",data={"account_id":a},files={"file":("repeat.csv",ambiguous.encode(),"text/csv")})
    assert r.status_code==200,r.text
    assert r.json()["counts"].get("review")==2
    imported=client.post(f"/api/imports/{r.json()['id']}/confirm",json={})
    assert imported.json()["inserted"]==0
    assert client.get("/api/transactions").json()["total"]==0


def test_mapping_unknown_headers_and_excel(client):
    a=new_account(client)
    weird="Quando;Cosa;Delta\n13/10/2026;Pane;-5,60\n"
    r=client.post("/api/imports/preview",data={"account_id":a},files={"file":("weird.csv",weird.encode(),"text/csv")})
    assert r.status_code==200,r.text
    assert r.json()["status"]=="needs_mapping"
    bid=r.json()["id"]
    r=client.put(f"/api/imports/{bid}/mapping",json={"mapping":{"date":"Quando","description":"Cosa","amount":"Delta"}})
    assert r.status_code==200,r.text
    assert r.json()["counts"]["new"]==1
    df=pd.DataFrame({"Data":["14/10/2026"],"Descrizione":["Libri"],"Importo":["-15,00"]})
    buff=io.BytesIO()
    df.to_excel(buff,index=False)
    r=client.post("/api/imports/preview",data={"account_id":a},files={"file":("file.xlsx",buff.getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code==200,r.text
    assert r.json()["counts"]["new"]==1


def test_deposit_and_portfolio_no_double_count(client):
    a=new_account(client,name="Deposito",kind="deposit",opening=500000)
    dep=client.post("/api/deposits",json={"account_id":a,"label":"Vincolo 12 mesi","principal_minor":500000,
       "annual_rate_percent":3.5,"start_date":"2026-10-13","maturity_date":"2027-10-13"})
    assert dep.status_code==200, dep.text
    account=client.get("/api/dashboard").json()
    assert account["total_eur_minor"]==500000
    assert account["deposits"][0]["estimated_net_interest_minor"]>0
    investment=new_account(client,name="Scalable",kind="brokerage",opening=None)
    asset=client.post("/api/holdings",json={"account_id":investment,"symbol":"BTC","name":"Bitcoin",
             "asset_type":"crypto","currency":"EUR","quantity":"0.001","price_per_unit":"65000.123456","cost_minor":5000})
    assert asset.status_code==200,asset.text
    assert client.get("/api/holdings").json()[0]["value_minor"] == 6500
    assert client.get("/api/dashboard").json()["total_eur_minor"] is None
    changed=client.patch("/api/accounts/"+investment,json={"balance_mode":"holdings"})
    assert changed.status_code==200
    assert client.get("/api/dashboard").json()["total_eur_minor"] == 506500


def test_reject_untrusted_pdf(client):
    a=new_account(client)
    r=client.post("/api/imports/preview",data={"account_id":a},files={"file":("bad.pdf",b"Fake PDF bytes","application/pdf")})
    assert r.status_code==415


def test_local_backup(client):
    r=client.post("/api/backup",json={"current_password":KEY})
    assert r.status_code==200
    assert r.content.startswith(b"SQLite format 3")



def test_paypal_ing_mirror_never_doubles_household_spending(client):
    ing=new_account(client,name="ING",opening=100000)
    paypal=new_account(client,name="PayPal",kind="paypal",opening=0)
    for account_id,filename,raw in (
        (ing,"ing.csv","Data;Descrizione;Importo\n13/10/2026;PAYPAL EUROPE;-24,90\n"),
        (paypal,"paypal.csv","Date,Name,Net,Currency,Status\n2026-10-13,Example Shop,-24.90,EUR,Completed\n"),
    ):
        r=client.post("/api/imports/preview",data={"account_id":account_id},files={"file":(filename,raw.encode(),"text/csv")})
        assert r.status_code==200,r.text
        done=client.post(f"/api/imports/{r.json()['id']}/confirm",json={})
        assert done.json()["inserted"]==1
    suggestions=client.get("/api/links/suggestions").json()
    assert len(suggestions)==1,suggestions
    suggestion=suggestions[0]
    link=client.post("/api/links",json={"left_tx_id":suggestion["paypal_id"],"right_tx_id":suggestion["ing_id"],"kind":"paypal_mirror"})
    assert link.status_code==200,link.text
    assert client.get("/api/links/suggestions").json()==[]
    assert client.get("/api/analytics").json()["by_currency"]["EUR"]["expenses_minor"]==2490
    enriched=client.get(f"/api/transactions/{suggestion['ing_id']}").json()
    assert enriched["description"]=="PAYPAL EUROPE"  # ING description preserved
    assert enriched["display_description"]=="PayPal · Example Shop"
    assert enriched["linked_paypal_id"]==suggestion["paypal_id"]
    assert enriched["raw"]["Descrizione"]=="PAYPAL EUROPE"
    assert any(x["display_description"]=="PayPal · Example Shop"
               for x in client.get("/api/transactions").json()["rows"])
    d=client.get("/api/dashboard").json()
    assert d["complete"] is True,d["issues"]
    assert d["total_eur_minor"]==97510


def test_manual_transfer_and_editing_resources(client):
    left=new_account(client,"Banca A",opening=100000)
    right=new_account(client,"Banca B",opening=50000)
    outgoing=client.post("/api/transactions",json={"account_id":left,"date":"2026-10-13","description":"Giroconto uscita","amount_minor":-10000})
    incoming=client.post("/api/transactions",json={"account_id":right,"date":"2026-10-13","description":"Giroconto entrata","amount_minor":10000})
    link=client.post("/api/links",json={"left_tx_id":outgoing.json()["id"],"right_tx_id":incoming.json()["id"],"kind":"transfer"})
    assert link.status_code==200,link.text
    assert client.get("/api/dashboard").json()["total_eur_minor"]==150000
    assert client.get("/api/analytics").json()["monthly_eur"]==[]
    p=client.post("/api/people",json={"name":"Alex"}).json()
    r=client.patch(f"/api/people/{p['id']}",json={"name":"Alex Test","color":"#aabbcc"})
    assert r.status_code==200 and r.json()["name"]=="Alex Test"
    dep=client.post("/api/deposits",json={"account_id":right,"label":"Vincolo","principal_minor":50000,
       "annual_rate_percent":3,"start_date":"2026-01-01","maturity_date":"2027-01-01"})
    assert dep.status_code==200,dep.text
    dep_id=dep.json()["id"]
    update=client.put(f"/api/deposits/{dep_id}",json={"account_id":right,"label":"Vincolo aggiornato","principal_minor":50000,
       "annual_rate_percent":4,"start_date":"2026-01-01","maturity_date":"2027-01-01"})
    assert update.status_code==200,update.text
    assert client.get("/api/deposits").json()[0]["annual_rate_percent"]==4
    position=client.post("/api/holdings",json={"account_id":right,"symbol":"X","name":"Strumento","asset_type":"stock","currency":"EUR",
        "quantity":"1","price_per_unit":"10.50"})
    assert position.status_code==200,position.text
    up=client.put(f"/api/holdings/{position.json()['id']}",json={"account_id":right,"symbol":"X","name":"Strumento","asset_type":"stock",
       "currency":"EUR","quantity":"2","price_per_unit":"10.50"})
    assert up.status_code==200,up.text
    assert client.get("/api/holdings").json()[0]["value_minor"]==2100



def test_import_more_than_500_rows_with_no_silent_truncation(client):
    """The API must expose every row so the paginated UI can approve all 530."""
    account=new_account(client,name="Bulk",opening=0)
    statement="Data;Descrizione;Importo\n"+"\n".join(
        f"13/10/2026;Movimento univoco {n:04d};-1,00" for n in range(530)
    )+"\n"
    response=client.post("/api/imports/preview",data={"account_id":account},
        files={"file":("large.csv",statement.encode("utf-8"),"text/csv")})
    assert response.status_code==200,response.text
    batch=response.json()
    assert len(batch["rows"])==530
    assert batch["counts"]["new"]==530
    selected_ids=[row["id"] for row in batch["rows"] if row["status"]=="new"]
    confirm=client.post(f"/api/imports/{batch['id']}/confirm",json={"accepted_ids":selected_ids})
    assert confirm.status_code==200,confirm.text
    assert confirm.json()["inserted"]==530
    assert client.get("/api/transactions",params={"limit":1000}).json()["total"]==530
    duplicate=client.post("/api/imports/preview",data={"account_id":account},
        files={"file":("same-again.csv",statement.encode("utf-8"),"text/csv")})
    assert duplicate.status_code==200,duplicate.text
    assert duplicate.json()["counts"].get("new",0)==0
    assert duplicate.json()["counts"]["duplicate"]==530


def test_investments_manual_cash_flows_and_no_phantom_profit(client):
    broker=client.post("/api/accounts",json={
        "name":"Scalable demo","provider":"Scalable","kind":"brokerage","currency":"EUR",
        "balance_mode":"manual","opening_balance_minor":3000000,
        "manual_balance_minor":3000000}).json()["account_id"]
    def save(kind,minor,date):
        data={"account_id":broker,"value_type":kind,"amount_minor":minor,
              "as_of":date,"label":kind,"notes":"",
              "apply_to_total":kind=="account_total"}
        res=client.post("/api/manual-values",json=data)
        assert res.status_code==200,res.text
        return res.json()
    save("account_total",3000000,"2026-09-01")
    save("capital_in",500000,"2026-09-15")
    save("account_total",3500000,"2026-09-30")
    result=client.get("/api/investments/overview").json()[0]
    assert result["initial_minor"]==3000000
    assert result["contributed_minor"]==500000
    assert result["profit_ex_flows_minor"]==0
    assert result["current_minor"]==3500000
    assert client.get("/api/dashboard").json()["total_eur_minor"]==3500000

    latest=save("account_total",3700000,"2026-10-14")
    result=client.get("/api/investments/overview").json()[0]
    assert result["profit_ex_flows_minor"]==200000
    edited={ "account_id":broker,"value_type":"account_total",
             "amount_minor":3650000,"as_of":"2026-10-14",
             "label":"Ultimo saldo","notes":"","apply_to_total":True }
    assert client.put(f"/api/manual-values/{latest['id']}",json=edited).status_code==200
    result=client.get("/api/investments/overview").json()[0]
    assert result["profit_ex_flows_minor"]==150000
    assert client.post("/api/manual-values",json={
         "account_id":broker,"value_type":"capital_in","amount_minor":-100,
         "as_of":"2026-10-14","label":"invalid"}).status_code==422


def test_deposit_creation_is_atomic_and_not_double_counted(client):
    body={"account_id":"__new__","new_bank":"Cherry Bank","label":"Vincolo Cherry",
          "principal_minor":500000,"annual_rate_percent":5.40,
          "start_date":"2026-05-16","maturity_date":"2026-11-16",
          "tax_percent":26,"notes":""}
    bad={**body,"maturity_date":"2026-01-01"}
    before=len(client.get("/api/accounts").json())
    assert client.post("/api/deposits",json=bad).status_code==422
    assert len(client.get("/api/accounts").json())==before
    r=client.post("/api/deposits",json=body)
    assert r.status_code==200,r.text
    assert len(client.get("/api/accounts").json())==before+1
    d=client.get("/api/deposits").json()[0]
    assert d["annual_rate_percent"]==5.4
    assert d["estimated_gross_interest_minor"]>d["estimated_net_interest_minor"]>0
    assert client.get("/api/dashboard").json()["total_eur_minor"]==500000



def test_manual_monthly_profit_delta_updates_balance_without_fake_trades(client):
    a=client.post("/api/accounts",json={
       "name":"Broker manuale","provider":"Broker Demo","kind":"brokerage",
       "currency":"EUR","opening_balance_minor":3000000,
       "manual_balance_minor":3000000,"balance_mode":"manual"}).json()["account_id"]
    def value(kind,amount,date):
        return client.post("/api/manual-values",json={
          "account_id":a,"value_type":kind,"amount_minor":amount,
          "as_of":date,"label":kind,"apply_to_total":kind=="account_total"})
    assert value("account_total",3000000,"2026-10-01").status_code==200
    r=client.post("/api/investments/monthly-change",json={
        "account_id":a,"amount_minor":30000,"as_of":"2026-10-10",
        "label":"Guadagno ottobre"})
    assert r.status_code==200,r.text
    assert r.json()["valuation"]["amount_minor"]==3030000
    assert value("capital_in",500000,"2026-10-11").status_code==200
    r=client.post("/api/investments/monthly-change",json={
        "account_id":a,"amount_minor":-20000,"as_of":"2026-10-14",
        "label":"Perdita breve periodo"})
    assert r.status_code==200,r.text
    assert r.json()["valuation"]["amount_minor"]==3510000
    assert r.json()["external_flows_minor"]==500000
    summary=client.get("/api/investments/overview").json()[0]
    assert summary["current_minor"]==3510000
    assert summary["profit_ex_flows_minor"]==10000
    assert client.get("/api/dashboard").json()["total_eur_minor"]==3510000
    invalid=client.post("/api/investments/monthly-change",json={
        "account_id":a,"amount_minor":-1000,"as_of":"2026-09-01"})
    assert invalid.status_code==422


def test_learning_card_merchant_category_updates_existing_history(client):
    aid=new_account(client,name="ING Test")
    descriptions=[
       "Operazione Mastercard del 10/10/2026 con Carta xxxxxx1833 presso A.D.C. ASSISTENZA DEN. - Transazione C-less.",
       "Operazione Mastercard del 11/10/2026 con Carta xxxxxx9999 presso A.D.C. ASSISTENZA DEN. - Transazione C-less."
    ]
    ids=[]
    for i,description in enumerate(descriptions):
        response=client.post("/api/transactions",json={
          "account_id":aid,"date":f"2026-10-{10+i:02d}",
          "description":description,"amount_minor":-2000,
          "kind":"ordinary"})
        assert response.status_code==200,response.text
        ids.append(response.json()["id"])
    assert all(x["category_display"]=="Da classificare"
               for x in client.get("/api/transactions").json()["rows"])
    applied=client.patch(f"/api/transactions/{ids[0]}",json={
       "category":"Visite mediche e ospedale","remember_category":True})
    assert applied.status_code==200,applied.text
    rows=client.get("/api/transactions").json()["rows"]
    assert all(x["category_display"]=="Visite mediche e ospedale" for x in rows)
    assert "A.D.C." in rows[0]["display_description"]
    assert "xxxxxxxx" not in rows[0]["display_description"]


def test_bulk_category_preview_only_confident_rules_and_is_idempotent(client):
    account=new_account(client,name="Conto per categorie",kind="checking")
    tests=[("Pagamento LIDL DEMO",-2100),("FARMACIA DEMO",-1300),
           ("Operazione non riconoscibile XYZ",-800)]
    for description,amount in tests:
        res=client.post("/api/transactions",json={
            "account_id":account,"date":"2026-10-14",
            "description":description,"amount_minor":amount,"kind":"ordinary"})
        assert res.status_code==200,res.text
    preview=client.get("/api/categories/auto-preview")
    assert preview.status_code==200,preview.text
    data=preview.json()
    assert data["eligible"]==2,data
    assert data["unresolved"]==1
    assert client.post("/api/categories/auto-classify",json={"confirm":False}).status_code==422
    assert client.post("/api/categories/auto-classify",json={"confirm":True}).json()["updated"]==2
    history=client.get("/api/transactions").json()["rows"]
    assert sum(x["category"]=="Da classificare" or x["category"] is None for x in history)==1
    assert client.post("/api/categories/auto-classify",json={"confirm":True}).json()["updated"]==0
