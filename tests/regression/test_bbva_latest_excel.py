"""BBVA latest-transactions workbook, synthetic-only regression cases.
No genuine financial statement is stored in this repository."""
from datetime import date,timedelta
from decimal import Decimal
from io import BytesIO
import pandas as pd
import pytest
from test_wallet_web import client, new_account
from app.services.parsers.statement import read_document, suggested, reconciliation


def fictional_export(n=235,break_balance=False):
    head=[[None]*10 for _ in range(5)]
    head[1][3]="Ultime transazioni"
    head[2][3]="Data di generazione del rapporto: 14/10/2026"
    head[4]=[None,"Data valuta","Data","Parola chiave","Movimento",
             "Importo","Valuta","Disponibile","Valuta","Osservazioni"]
    created=[]
    balance=Decimal("1000.00")
    for i in range(n):
        when=date(2025,2,5)+timedelta(days=i)
        amount=Decimal("1.23") if i%3==0 else Decimal("-2.00")
        balance+=amount
        desc=f"ESERCENTE DEMO {i:03d}"
        note="1234567812345678 "+desc
        created.append([None,when.strftime("%d/%m/%Y"),
                        when.strftime("%d/%m/%Y"),desc,
                        "Pagamento con carta",float(amount),"EUR",float(balance),
                        "EUR",note])
    created=list(reversed(created))
    if break_balance:
        created[7][7]+=1
    output=BytesIO()
    with pd.ExcelWriter(output,engine="openpyxl") as writer:
        pd.DataFrame(head+created).to_excel(writer,sheet_name="Informe BBVA",
                                            header=False,index=False)
    return output.getvalue()


def test_bbva_full_history_parses_and_reconciles_every_balance():
    blob=fictional_export()
    headers,rows,warnings=read_document(blob,"Ultime transazioni.xlsx")
    assert len(rows)==235
    mapping=suggested(headers)
    assert mapping["date"]=="Data"
    assert mapping["value_date"]=="Data valuta"
    assert mapping["description"]=="Parola chiave"
    assert mapping["amount"]=="Importo"
    assert mapping["running_balance"]=="Disponibile"
    assert mapping["currency"]=="Valuta"
    assert mapping["notes"]=="Osservazioni"
    assert "1234567812345678" not in str(rows)
    assert "•••• 5678" in rows[0]["Osservazioni"]
    assert any("BBVA Ultime transazioni" in w for w in warnings)
    analysis=reconciliation(rows,mapping)
    assert analysis["balanced"] is True
    assert analysis["unverified_count"]==0
    assert analysis["checked_transitions"]==234
    assert analysis["opening_minor"]==100000
    assert analysis["difference_minor"]==0


def test_bbva_continuity_detects_corrupted_running_balance():
    headers,rows,_=read_document(fictional_export(break_balance=True),"Ultime transazioni.xlsx")
    result=reconciliation(rows,suggested(headers))
    assert result["balanced"] is False
    assert result["unverified_count"]>=1


def test_bbva_account_guard_preview_import_and_no_reimport(client):
    blob=fictional_export()
    wrong=new_account(client,name="ING Synthetic",kind="checking")
    response=client.post("/api/imports/preview",data={"account_id":wrong},
        files={"file":("Ultime transazioni.xlsx",blob,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert response.status_code==422,response.text
    assert "BBVA" in response.text
    target=new_account(client,name="BBVA Demo",kind="checking",opening=100000)
    # The provider name is used as both account name and provider by this fixture.
    r=client.post("/api/imports/preview",data={"account_id":target},
        files={"file":("Ultime transazioni.xlsx",blob,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code==200,r.text
    payload=r.json()
    assert payload["counts"]["new"]==235,payload["counts"]
    assert payload["reconciliation"]["balanced"] is True
    assert payload["reconciliation"]["checked_transitions"]==234
    assert "1234567812345678" not in str(payload)
    confirmed=client.post(f"/api/imports/{payload['id']}/confirm",json={})
    assert confirmed.status_code==200,confirmed.text
    assert confirmed.json()["inserted"]==235
    second=client.post("/api/imports/preview",data={"account_id":target},
        files={"file":("Ultime transazioni.xlsx",blob,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert second.status_code==200
    assert second.json()["status"]=="already_imported"
    assert client.get("/api/transactions").json()["total"]==235
