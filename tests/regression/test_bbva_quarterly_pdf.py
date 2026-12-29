"""BBVA quarterly PDF: entirely fabricated account numbers/names/amounts.

The table layout, period (dates without year), running balance and bank summary
structure match the uploaded template. Never commit real financial documents.
"""
from helpers import reset_db
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate,Table,TableStyle,Paragraph,Spacer

from app.db.database import Base,engine
from app.main import app
from app.services.parsers.statement import read_document,detect_document_identity
from app.services.parsers.money import StatementError

KEY="synthetic-pdf-bbva-quarterly-key-longer-than-32"


def fictitious_bbva_pdf(account_num="001",quarter="01/07/2026 fino a 01/10/2026",
                       rows=None,opening="500,00",closing="500,08",include_period=True):
    if rows is None:
        rows=[
          ("02/07","01/07","LIQUIDAZIONE INTERESSI-COMMISSIONI-SPESE ACCREDITO 0,50% A FRONTE DEL SALDO MENSILE","0,02","500,02"),
          ("06/08","01/08","LIQUIDAZIONE INTERESSI-COMMISSIONI-SPESE ACCREDITO 0,60% A FRONTE DEL SALDO MENSILE","0,03","500,05"),
          ("03/09","01/09","LIQUIDAZIONE INTERESSI-COMMISSIONI-SPESE ACCREDITO 0,60% A FRONTE DEL SALDO MENSILE","0,03","500,08"),
        ]
    buff=BytesIO()
    doc=SimpleDocTemplate(buff,pagesize=A4,topMargin=45,bottomMargin=45)
    styles=getSampleStyleSheet()
    parts=[
      Paragraph("BBVA BANCO BILBAO VIZCAYA ARGENTARIA",styles["Normal"]),
      Paragraph("Estratto conto trimestrale",styles["Normal"]),
      Paragraph("IBAN: IT00 Q000 0000 0000 0000 0000 "+account_num,styles["Normal"]),
      Paragraph("BIC: BBVAITMMXXX",styles["Normal"]),
    ]
    if include_period:
        parts.append(Paragraph("Periodo di riferimento "+quarter,styles["Normal"]))
    parts.append(Paragraph("Saldo inizio trimestre: "+opening+" (EUR)",styles["Normal"]))
    parts.append(Spacer(1,15))
    headers=("Data contabile","Data valuta","Causale","Importo (EUR)","Saldo (EUR)")
    table=Table([[Paragraph(str(x),styles["Normal"]) for x in entry]
                 for entry in [headers,*rows]],colWidths=[70,65,230,75,70],repeatRows=1)
    table.setStyle(TableStyle([("GRID",(0,0),(-1,-1),0.25,colors.grey)]))
    parts.extend([table,Spacer(1,15),
                  Paragraph("Saldo fine trimestre: "+closing+" (EUR)",styles["Normal"])])
    doc.build(parts)
    return buff.getvalue()


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY",KEY)
    monkeypatch.setenv("WALLET_COOKIE_SECURE","0")
    reset_db(KEY)
    with TestClient(app) as c:
        login=c.post("/api/auth/login",json={"password":KEY})
        assert login.status_code==200,login.text
        c.headers["X-Wallet-CSRF"]=login.json()["csrf"]
        yield c


def make_account(c,name,provider="BBVA",opening=50000):
    res=c.post("/api/accounts",json={"name":name,"provider":provider,"kind":"checking",
        "currency":"EUR","opening_balance_minor":opening,"balance_mode":"ledger"})
    assert res.status_code==200,res.text
    return res.json()["account_id"]


def upload(c,aid,blob,name="estratto_bbva_sintetico.pdf"):
    return c.post("/api/imports/preview",data={"account_id":aid},
         files={"file":(name,blob,"application/pdf")})


def test_quarterly_bbva_pdf_dates_three_movements_reconciliation(client):
    aid=make_account(client,"BBVA first demo")
    raw=fictitious_bbva_pdf()
    headers,rows,warnings=read_document(raw,"BBVA.pdf")
    assert len(rows)==5
    assert len(headers)==5
    assert rows[0]["Causale"]=="Saldo iniziale"
    assert rows[-1]["Causale"]=="Saldo finale"
    assert rows[1]["Data contabile"]=="2026-07-02"
    assert rows[2]["Data contabile"]=="2026-08-06"
    assert rows[3]["Data contabile"]=="2026-09-03"
    assert rows[1]["Data valuta"]=="2026-07-01"
    assert rows[1]["Importo (EUR)"]=="0,02"
    assert rows[3]["Saldo (EUR)"]=="500,08"
    assert "trimestrale" in warnings[0]
    batch=upload(client,aid,raw)
    assert batch.status_code==200,batch.text
    data=batch.json()
    assert data["counts"]=={"new":3,"ignored":2},data["counts"]
    assert data["mapping"]["description"]=="Causale"
    assert data["mapping"]["running_balance"]=="Saldo (EUR)"
    assert data["reconciliation"]["opening_minor"]==50000
    assert data["reconciliation"]["closing_minor"]==50008
    assert data["reconciliation"]["sum_movements_minor"]==8
    assert data["reconciliation"]["balanced"] is True
    assert data["statement_account"]["detected"] is True
    assert data["statement_account"]["verified"] is False
    assert data["statement_account"]["last4"]=="0001"
    assert all("IT00" not in str(row) for row in data["rows"])
    confirmed=client.post(f"/api/imports/{data['id']}/confirm",json={})
    assert confirmed.status_code==200,confirmed.text
    assert confirmed.json()["inserted"]==3
    history=client.get("/api/transactions").json()
    assert history["total"]==3
    assert [r["date"] for r in history["rows"]]==[
        "2026-09-03","2026-08-06","2026-07-02"]
    assert {r["category_display"] for r in history["rows"]}=={"Interessi e rendimenti"}
    assert all(r["display_description"]=="Interessi sul saldo · BBVA" for r in history["rows"])
    assert all("LIQUIDAZIONE" in r["description"] for r in history["rows"])
    assert client.get("/api/dashboard").json()["total_eur_minor"]==50008
    assert client.get("/api/analytics").json()["by_currency"]["EUR"]["income_minor"]==8
    assert client.get("/api/imports").json()[0]["id"]==data["id"]


def test_two_bbva_people_same_pdf_layout_account_identity_enforced(client):
    one=make_account(client,"BBVA Person A",opening=50000)
    two=make_account(client,"BBVA Person B",opening=50000)
    first_pdf=fictitious_bbva_pdf("001")
    second_pdf=fictitious_bbva_pdf("002")
    first=upload(client,one,first_pdf)
    assert first.status_code==200,first.text
    aid=first.json()["id"]
    assert client.post(f"/api/imports/{aid}/confirm",json={}).json()["inserted"]==3
    # The same real bank identifier cannot be imported into an unrelated owner's
    # account even though both accounts share the bank and the PDF layout.
    wrong=upload(client,two,first_pdf)
    assert wrong.status_code==409
    assert "BBVA Person A" in wrong.json()["detail"]
    assert "IT00" not in wrong.text
    other=upload(client,two,second_pdf)
    assert other.status_code==200,other.text
    assert other.json()["statement_account"]["last4"]=="0002"
    assert other.json()["mapping"]["date"]=="Data contabile"
    assert client.post(f"/api/imports/{other.json()['id']}/confirm",json={}).json()["inserted"]==3
    assert client.get("/api/transactions",params={"account_id":one}).json()["total"]==3
    assert client.get("/api/transactions",params={"account_id":two}).json()["total"]==3
    mismatch=upload(client,one,second_pdf)
    assert mismatch.status_code==409
    same=upload(client,one,first_pdf)
    assert same.status_code==200,same.text
    assert same.json()["duplicate_upload"] is True
    assert same.json()["counts"]["duplicate"]==3
    assert same.json()["counts"]["ignored"]==2
    assert same.json()["status"]=="already_imported"
    # Re-uploading an identical PDF must not appear as two different import files.
    assert len(client.get("/api/imports").json())==2


def test_bbva_document_wrong_provider_rejected_before_creating_batch(client):
    other=make_account(client,"ING bank demo",provider="ING")
    response=upload(client,other,fictitious_bbva_pdf())
    assert response.status_code==409
    assert client.get("/api/imports").json()==[]


def test_pdf_dates_spanning_new_year_are_unambiguous(client):
    aid=make_account(client,"BBVA winter")
    pdf=fictitious_bbva_pdf(quarter="01/12/2025 fino a 01/03/2026",
         rows=[("04/01","03/01","INTERESSI SUL SALDO", "0,08","500,08")])
    batch=upload(client,aid,pdf)
    assert batch.status_code==200,batch.text
    rows=batch.json()["rows"]
    assert rows[1]["date"]=="2026-01-04"
    assert rows[1]["status"]=="new"


def test_yearless_pdf_without_reference_period_fails_closed():
    doc=fictitious_bbva_pdf(include_period=False)
    with pytest.raises(StatementError,match="periodo di riferimento"):
        read_document(doc,"BBVA.pdf")


def test_broken_pdf_refused_without_inventing_rows(client):
    account=make_account(client,"BBVA dummy")
    result=upload(client,account,b"%PDF-definitely-not-a-valid-document")
    assert result.status_code==415
    assert client.get("/api/imports").json()==[]
