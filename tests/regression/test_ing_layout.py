"""Synthetic statement tests based on header *structure*, never actual banking data."""
from helpers import reset_db
from datetime import date
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from app.services.parsers.statement import suggested,read_document,build_preview
from app.main import app
from app.db.database import Base,engine,Account,SessionLocal

KEY="synthetic-ing-private-test-key-32characters"


def fake_ing_statement(count=98, start=0):
    headers=["DATA CONTABILE","DATA VALUTA","USCITE","ENTRATE","CAUSALE","DESCRIZIONE OPERAZIONE"]
    lines=[";".join(headers)]
    for i in range(start,start+count):
        day=(i%28)+1
        when=f"{day:02d}/09/2026"
        income=(i%5==0)
        amount=f"{i+1:02d},50"
        out="" if income else "-"+amount
        incoming="+"+amount if income else ""
        causale="" if i%51==0 else "OPERAZIONE SINTETICA"
        details=f"Descrizione estesa fittizia movimento numero {i:04d}"
        lines.append(";".join([when,when,out,incoming,causale,details]))
    return ("\r\n".join(lines)+"\r\n").encode("utf-8-sig")


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY",KEY)
    reset_db(KEY)
    with TestClient(app) as test:
        r=test.post("/api/auth/login",json={"password":KEY})
        assert r.status_code==200,r.text
        test.headers["X-Wallet-CSRF"]=r.json()["csrf"]
        yield test


def create_account(client,provider="ING"):
    result=client.post("/api/accounts",json={"name":provider+" esempio",
         "provider":provider,"kind":"checking","currency":"EUR","balance_mode":"ledger",
         "opening_balance_minor":0})
    assert result.status_code==200,result.text
    return result.json()["account_id"]


def test_ing_true_six_columns_using_exclusively_synthetic_values(client):
    account=create_account(client)
    file_bytes=fake_ing_statement(98)
    headers,rows,warnings=read_document(file_bytes,"ing_test.csv")
    assert len(headers)==6
    assert len(rows)==98
    assert not warnings
    mapping=suggested(headers)
    assert mapping["date"]=="DATA CONTABILE"
    assert mapping["debit"]=="USCITE"
    assert mapping["credit"]=="ENTRATE"
    # Vital: full description, not shorter CAUSALE (which may be blank).
    assert mapping["description"]=="DESCRIZIONE OPERAZIONE"
    assert "currency" not in mapping # DATA VALUTA is a date, not the currency

    first=client.post("/api/imports/preview",data={"account_id":account},
        files={"file":("ing_test.csv",file_bytes,"text/csv")})
    assert first.status_code==200,first.text
    batch=first.json()
    assert batch["counts"]["new"]==98
    assert len(batch["rows"])==98
    assert all(x["description"]==f"Descrizione estesa fittizia movimento numero {i:04d}" for i,x in enumerate(batch["rows"]))
    assert all(x["raw"]["DATA VALUTA"] for x in batch["rows"])
    assert all("CAUSALE" in x["raw"] for x in batch["rows"])
    assert batch["rows"][0]["amount_minor"]==150
    assert batch["rows"][1]["amount_minor"]==-250

    confirmed=client.post(f"/api/imports/{batch['id']}/confirm",json={})
    assert confirmed.status_code==200,confirmed.text
    assert confirmed.json()["inserted"]==98

    same=client.post("/api/imports/preview",data={"account_id":account},
        files={"file":("renamed-ing.csv",file_bytes,"text/csv")})
    assert same.status_code==200,same.text
    assert same.json()["counts"]["duplicate"]==98
    assert same.json()["counts"].get("new",0)==0

    overlap=fake_ing_statement(42,start=60)
    second=client.post("/api/imports/preview",data={"account_id":account},
        files={"file":("overlap.csv",overlap,"text/csv")})
    assert second.status_code==200,second.text
    assert second.json()["counts"]["duplicate"]==38
    assert second.json()["counts"]["new"]==4
    confirmed=client.post(f"/api/imports/{second.json()['id']}/confirm",json={})
    assert confirmed.json()["inserted"]==4
    assert client.get("/api/transactions",params={"limit":500}).json()["total"]==102


def test_arbitrary_new_institution_with_unknown_headers_manual_mapping(client):
    account=create_account(client,"Fineco")
    text="Quando registrato;Motivo dettagliato;Variazione euro\n14/10/2026;Acquisto sintetico con carta;-45,30\n"
    upload=client.post("/api/imports/preview",data={"account_id":account},
        files={"file":("fineco_custom.csv",text.encode(),"text/csv")})
    assert upload.status_code==200,upload.text
    assert upload.json()["status"]=="needs_mapping"
    bid=upload.json()["id"]
    mapped=client.put(f"/api/imports/{bid}/mapping",json={"mapping":{
        "date":"Quando registrato","description":"Motivo dettagliato","amount":"Variazione euro"}})
    assert mapped.status_code==200,mapped.text
    assert mapped.json()["counts"]["new"]==1
    confirmed=client.post(f"/api/imports/{bid}/confirm",json={})
    assert confirmed.json()["inserted"]==1
    assert client.get("/api/transactions").json()["total"]==1
    next_account=create_account(client,"Fineco")
    next_upload=client.post("/api/imports/preview",data={"account_id":next_account},
        files={"file":("next-month.csv",("Quando registrato;Motivo dettagliato;Variazione euro\n"
                    "15/10/2026;Pagamento nuovo di test;-25,00\n").encode(),"text/csv")})
    assert next_upload.status_code==200,next_upload.text
    assert next_upload.json()["mapping_profile_reused"] is True
    assert next_upload.json()["counts"]["new"]==1


def test_overlapping_identical_but_distinct_real_payments_never_silently_discarded(client):
    account=create_account(client)
    statement=("Data;Descrizione;Importo\n"
               "14/10/2026;Due caffe identici;-3,40\n"
               "14/10/2026;Due caffe identici;-3,40\n")
    r=client.post("/api/imports/preview",data={"account_id":account},
        files={"file":("ambiguous.csv",statement.encode(),"text/csv")})
    assert r.status_code==200,r.text
    assert r.json()["counts"]["review"]==2
    committed=client.post(f"/api/imports/{r.json()['id']}/confirm",json={})
    assert committed.json()["inserted"]==0
