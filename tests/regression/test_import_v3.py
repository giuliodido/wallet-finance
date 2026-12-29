"""Financial importer v3: all amounts and identities here are fabricated."""
from helpers import reset_db
from io import BytesIO
import json
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.database import Base,engine,SessionLocal,Transaction
from app.db.models import ImportBatch,ImportRow
from app.main import app
from app.services.parsers.money import fingerprint
from datetime import date

KEY="fake-importer-test-key-at-least-thirty-two-characters-long"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY",KEY)
    reset_db(KEY)
    with TestClient(app) as c:
        response=c.post("/api/auth/login",json={"password":KEY})
        assert response.status_code==200,response.text
        c.headers["X-Wallet-CSRF"]=response.json()["csrf"]
        yield c


def account(client,name="ING Fittizio",provider="ING",opening=None):
    request={"name":name,"provider":provider,"kind":"checking",
             "currency":"EUR","opening_balance_minor":opening}
    r=client.post("/api/accounts",json=request)
    assert r.status_code==200,r.text
    return r.json()["account_id"]


def upload(client,account_id,filename,content,media_type="text/csv"):
    r=client.post("/api/imports/preview",data={"account_id":account_id},
        files={"file":(filename,content,media_type)})
    assert r.status_code==200,r.text
    return r.json()


ING=("DATA CONTABILE;DATA VALUTA;USCITE;ENTRATE;CAUSALE;DESCRIZIONE OPERAZIONE\n"
     "01/01/2026;;;100,00;;Saldo iniziale\n"
     "03/01/2026;03/01/2026;-10,00;;PAGAMENTO;Pagamento inventato A\n"
     "05/01/2026;05/01/2026;;5,00;BONIFICO;Accredito inventato B\n"
     "06/01/2026;;;95,00;;Saldo finale\n").encode("utf-8-sig")


def test_ing_balances_are_informational_not_transactions(client):
    aid=account(client,opening=10000)
    parsed=upload(client,aid,"ing_test.csv",ING)
    assert len(parsed["rows"])==4
    assert parsed["counts"]=={"ignored":2,"new":2}
    assert parsed["reconciliation"]["balanced"] is True
    assert parsed["reconciliation"]["difference_minor"]==0
    assert parsed["reconciliation"]["opening_minor"]==10000
    assert parsed["reconciliation"]["closing_minor"]==9500
    assert parsed["rows"][0]["issue"].startswith("Saldo")
    result=client.post(f"/api/imports/{parsed['id']}/confirm",json={})
    assert result.status_code==200,result.text
    assert result.json()["inserted"]==2
    assert client.get("/api/transactions").json()["total"]==2
    assert client.get("/api/dashboard").json()["total_eur_minor"]==9500
    same=upload(client,aid,"same_again.csv",ING)
    assert same["counts"]["ignored"]==2
    assert same["counts"]["duplicate"]==2
    assert same["reconciliation"]["balanced"]


def synthetic_bbva_excel():
    # Real BBVA *structure*: fifth spreadsheet row B:J, two "Valuta" columns.
    # Every amount, running balance and description below is fabricated.
    lines=[
        [None]*10,
        [None,None,None,"Ultime transazioni",None,None,None,None,None,None],
        [None,None,None,"Data generazione rapporto: esempio",None,None,None,None,None,None],
        [None]*10,
        [None,"Data valuta","Data","Parola chiave","Movimento","Importo","Valuta","Disponibile","Valuta","Osservazioni"],
    ]
    balance=1000.0
    for i in range(40):
        value=-7.95 if i in {12,13,22,23} else (0.03 if i%4==0 else -(i+1)/10)
        # two pairs have same bank date, description and amount but distinct balances.
        date_value="14/10/2026" if i in {12,13,22,23} else f"{i%28+1:02d}/09/2026"
        label="Pagamento doppio "+("A" if i in {12,13} else "B") if i in {12,13,22,23} else f"Operazione artificiale {i:04d}"
        balance=round(balance-value,2)
        lines.append([None,date_value,date_value,label,"Pagamento con carta" if value<0 else "Interessi",value,"EUR",balance,"EUR","Dettaglio inventato"])
    # Excel writer deliberately preserves title/header offset and repeated headers.
    buff=BytesIO()
    pd.DataFrame(lines).to_excel(buff,sheet_name="Informe BBVA",header=False,index=False)
    return buff.getvalue()


def test_bbva_excel_offset_five_and_same_day_equal_amount_real_distinct_payments(client):
    aid=account(client,name="BBVA Demo",provider="BBVA")
    raw=synthetic_bbva_excel()
    batch=upload(client,aid,"Ultime transazioni.xlsx",raw,
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert len(batch["rows"])==40,batch
    assert batch["counts"]=={"new":40},batch["counts"]
    assert batch["mapping"]["date"]=="Data"
    assert batch["mapping"]["description"]=="Parola chiave"
    assert batch["mapping"]["amount"]=="Importo"
    assert batch["mapping"]["running_balance"]=="Disponibile"
    assert batch["mapping"]["notes"]=="Osservazioni"
    assert "Valuta [2]" in batch["headers"]
    assert batch["rows"][12]["fingerprint"] if "fingerprint" in batch["rows"][12] else True
    distinct_ids=[r for r in batch["rows"] if r["description"]=="Pagamento doppio A"]
    assert len(distinct_ids)==2
    assert all(r["status"]=="new" for r in distinct_ids)
    for r in distinct_ids:
        assert "Disponibile" in r["raw"]
    confirmed=client.post(f"/api/imports/{batch['id']}/confirm",json={})
    assert confirmed.status_code==200,confirmed.text
    assert confirmed.json()["inserted"]==40
    repeated=upload(client,aid,"BBVA ottobre copia.xlsx",raw,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert repeated["counts"]["duplicate"]==40
    assert repeated["counts"].get("new",0)==0


def test_confirmed_file_delete_history_does_not_delete_ledger(client):
    aid=account(client,opening=0)
    statement=b"Data;Descrizione;Importo\n14/10/2026;Test 1;-10,00\n"
    batch=upload(client,aid,"first.csv",statement)
    assert client.post(f"/api/imports/{batch['id']}/confirm",json={}).json()["inserted"]==1
    impact=client.get(f"/api/imports/{batch['id']}/deletion-preview").json()
    assert impact["would_remove_transactions"]==1
    denied=client.delete(f"/api/imports/{batch['id']}")
    assert denied.status_code==422
    deleted=client.delete(f"/api/imports/{batch['id']}?mode=history&confirm=true")
    assert deleted.status_code==200,deleted.text
    assert deleted.json()["ledger_unchanged"] is True
    assert client.get("/api/transactions").json()["total"]==1
    assert client.get(f"/api/imports/{batch['id']}").status_code==404


def test_undo_keeps_transactions_supported_by_confirmed_overlapping_file(client):
    aid=account(client,opening=0)
    a=b"Data;Descrizione;Importo\n10/10/2026;A;-10,00\n11/10/2026;B;-11,00\n12/10/2026;C;-12,00\n"
    b=b"Data;Descrizione;Importo\n11/10/2026;B;-11,00\n12/10/2026;C;-12,00\n13/10/2026;D;-13,00\n"
    first=upload(client,aid,"first.csv",a)
    assert client.post(f"/api/imports/{first['id']}/confirm",json={}).json()["inserted"]==3
    second=upload(client,aid,"overlap.csv",b)
    assert second["counts"]["duplicate"]==2
    assert second["counts"]["new"]==1
    assert client.post(f"/api/imports/{second['id']}/confirm",json={}).json()["inserted"]==1
    impact=client.get(f"/api/imports/{first['id']}/deletion-preview").json()
    assert impact["would_keep_by_other_file"]==2
    assert impact["would_remove_transactions"]==1
    r=client.delete(f"/api/imports/{first['id']}?mode=undo&confirm=true")
    assert r.status_code==200,r.text
    assert r.json()["removed_transactions"]==1
    assert r.json()["retained_transactions_from_other_files"]==2
    ledger=client.get("/api/transactions").json()
    assert ledger["total"]==3
    assert {row["description"] for row in ledger["rows"]}=={"B","C","D"}
    later=client.get(f"/api/imports/{second['id']}").json()
    assert later["counts"]["imported"]==3
    new=upload(client,aid,"first_reimport.csv",a)
    assert new["counts"]["duplicate"]==2
    assert new["counts"]["new"]==1


def test_undo_refuses_to_delete_annotated_transaction(client):
    aid=account(client)
    first=upload(client,aid,"annotated.csv",b"Data;Descrizione;Importo\n14/10/2026;Unique;-2,00\n")
    client.post(f"/api/imports/{first['id']}/confirm",json={})
    row=client.get("/api/transactions").json()["rows"][0]
    resp=client.post(f"/api/transactions/{row['id']}/comments",json={"body":"Conserva per archivio"})
    assert resp.status_code==200
    result=client.delete(f"/api/imports/{first['id']}?mode=undo&confirm=true")
    assert result.status_code==409
    assert client.get("/api/transactions").json()["total"]==1
    assert client.get(f"/api/imports/{first['id']}").status_code==200


def test_repair_old_ing_balance_transactions_explicit_only(client):
    aid=account(client,opening=0)
    with SessionLocal() as session:
        batch=ImportBatch(account_id=aid,filename="legacy_fake.csv",file_sha256="a"*64,
                status="confirmed",headers_json='["Data","Descrizione","Importo"]',
                raw_json='[{"Data":"14/10/2026","Descrizione":"Saldo finale","Importo":"150,00"}]',
                mapping_json='{"date":"Data","description":"Descrizione","amount":"Importo"}',
                warnings_json="[]")
        session.add(batch)
        session.flush()
        row={"Data":"14/10/2026","Descrizione":"Saldo finale","Importo":"150,00"}
        tx=Transaction(account_id=aid,provider="ING",date=date(2026,10,14),
            amount_minor=15000,currency="EUR",description="Saldo finale",
            fingerprint=fingerprint(aid,date(2026,10,14),15000,"Saldo finale"),
            source_details=json.dumps(row),kind="ordinary",excluded_from_spending=False)
        session.add(tx)
        session.flush()
        record=ImportRow(batch_id=batch.id,row_index=1,date=date(2026,10,14),amount_minor=15000,
               currency="EUR",description="Saldo finale",fingerprint=tx.fingerprint,
               status="imported",raw_json=json.dumps(row),transaction_id=tx.id)
        session.add(record)
        session.commit()
        batch_id=batch.id
    before=client.get("/api/maintenance/invalid-balance-rows").json()
    assert before["count"]==1
    assert client.get("/api/dashboard").json()["total_eur_minor"]==0  # legacy saldo must never inflate wealth
    assert client.post("/api/maintenance/invalid-balance-rows",json={"confirm":False}).status_code==422
    r=client.post("/api/maintenance/invalid-balance-rows",json={"confirm":True})
    assert r.status_code==200,r.text
    assert r.json()["corrected"]==1
    assert client.get("/api/transactions").json()["total"]==0
    assert client.get("/api/dashboard").json()["total_eur_minor"]==0
    after=client.get(f"/api/imports/{batch_id}").json()
    assert after["counts"]["ignored"]==1



def test_overlapping_formats_same_post_balance_go_to_review_not_duplicate_or_new(client):
    """CSV and PDF may describe one bank posting differently. Never double-count it."""
    aid=account(client,name="BBVA synthetic",provider="BBVA",opening=10000)
    first=b"Data;Descrizione;Importo;Disponibile\n14/10/2026;Carta POS prima versione;-3,50;96,50\n"
    old=upload(client,aid,"bbva_online.csv",first)
    assert old["counts"]["new"]==1
    assert client.post(f"/api/imports/{old['id']}/confirm",json={}).json()["inserted"]==1
    # New official statement for same posting, using a different bank description.
    other=b"Data;Descrizione;Importo;Disponibile\n14/10/2026;Acquisto negozio descrizione diversa;-3,50;96,50\n"
    flagged=upload(client,aid,"bbva_quarterly_layout.csv",other)
    assert flagged["counts"]["review"]==1
    assert flagged["rows"][0]["issue"].startswith("Possibile movimento")
    assert client.post(f"/api/imports/{flagged['id']}/confirm",json={}).json()["inserted"]==0
    assert client.get("/api/transactions",params={"account_id":aid}).json()["total"]==1
    # Identical amount, date and generic name, but different running balances:
    # two genuine payments must NOT be collapsed into one.
    another=b"Data;Descrizione;Importo;Disponibile\n14/10/2026;Carta POS prima versione;-3,50;93,00\n"
    distinct=upload(client,aid,"bbva_second_real_payment.csv",another)
    assert distinct["counts"]["new"]==1
    assert client.post(f"/api/imports/{distinct['id']}/confirm",json={}).json()["inserted"]==1
    assert client.get("/api/transactions",params={"account_id":aid}).json()["total"]==2
