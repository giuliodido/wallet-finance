"""BBVA quarterly PDF regression with NO personal data from any real statement.

Constructs a fake multi-column PDF with 3 interest transactions, opening and
closing informational balances, and a made-up IBAN-like identifier. The source
user PDF must never be put in GitHub, even in a private repository.
"""
from helpers import reset_db
from io import BytesIO
import pytest
from fastapi.testclient import TestClient
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from app.db.database import Base, engine
from app.main import app

KEY="synthetic-pdf-tests-only-a-long-secret-never-use-production"


def make_pdf(account_suffix="9999", ending="500,08", middle_amount="0,03"):
    out=BytesIO()
    styles=getSampleStyleSheet()
    doc=SimpleDocTemplate(out,pagesize=A4,topMargin=36,bottomMargin=36)
    lines=[
       Paragraph("BANCO BILBAO VIZCAYA ARGENTARIA, S.A. - Filiale italiana",styles["Normal"]),
       Spacer(1,12),
       Paragraph("BBVA - Estratto conto trimestrale",styles["Title"]),
       Paragraph("IBAN: IT00 X000 0000 0000 0000 0000 "+account_suffix,styles["Normal"]),
       Paragraph("BIC: BBVAITMMXXX",styles["Normal"]),
       Paragraph("Titolare/i: UTENTE COMPLETAMENTE FITTIZIO",styles["Normal"]),
       Spacer(1,9),
       Paragraph("Periodo di riferimento 01/07/2026 fino a 01/10/2026",styles["Normal"]),
       Paragraph("Saldo inizio trimestre: 500,00 (EUR)",styles["Normal"]),
       Spacer(1,12)
    ]
    rows=[
      ["Data contabile","Data valuta","Causale","Importo\n(EUR)","Saldo\n(EUR)"],
      ["02/07","01/07","LIQUIDAZIONE INTERESSI-COMMISSIONI-SPESE\nACCREDITO 0,50% A FRONTE DEL SALDO MENSILE","0,02","500,02"],
      ["06/08","01/08","LIQUIDAZIONE INTERESSI-COMMISSIONI-SPESE\nACCREDITO 0,60% A FRONTE DEL SALDO MENSILE",middle_amount,"500,05"],
      ["03/09","01/09","LIQUIDAZIONE INTERESSI-COMMISSIONI-SPESE\nACCREDITO 0,60% A FRONTE DEL SALDO MENSILE","0,03",ending],
    ]
    t=Table(rows,colWidths=[70,67,245,65,60],rowHeights=[44,62,62,62])
    t.setStyle(TableStyle([
        ("GRID",(0,0),(-1,-1),0.5,colors.lightgrey),
        ("BACKGROUND",(0,0),(-1,0),colors.lightblue),
        ("VALIGN",(0,0),(-1,-1),"MIDDLE"),
        ("FONTNAME",(0,0),(-1,-1),"Helvetica"),
        ("FONTSIZE",(0,0),(-1,-1),8),
    ]))
    lines.extend([t,Spacer(1,9),Paragraph("Saldo fine trimestre: "+ending+" (EUR)",styles["Normal"])])
    doc.build(lines)
    return out.getvalue()


@pytest.fixture()
def c(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY",KEY)
    reset_db(KEY)
    with TestClient(app) as client:
        r=client.post("/api/auth/login",json={"password":KEY})
        assert r.status_code==200,r.text
        client.headers["X-Wallet-CSRF"]=r.json()["csrf"]
        yield client


def create(c,name="BBVA Test",provider="BBVA"):
    r=c.post("/api/accounts",json={"name":name,"provider":provider,"kind":"checking",
         "currency":"EUR","balance_mode":"ledger","opening_balance_minor":50000})
    assert r.status_code==200,r.text
    return r.json()["account_id"]


def preview(c,aid,pdf):
    return c.post("/api/imports/preview",data={"account_id":aid},
                  files={"file":("BBVA_period_fake.pdf",pdf,"application/pdf")})


def test_synthetic_quarterly_pdf_exact_accounting_and_no_balance_transactions(c):
    aid=create(c)
    pdf=make_pdf()
    r=preview(c,aid,pdf)
    assert r.status_code==200,r.text
    result=r.json()
    assert result["counts"]["new"]==3,result["counts"]
    assert result["counts"]["ignored"]==2,result["counts"]
    assert result["reconciliation"]["balanced"] is True,result["reconciliation"]
    assert result["reconciliation"]["opening_minor"]==50000
    assert result["reconciliation"]["closing_minor"]==50008
    assert result["reconciliation"]["difference_minor"]==0
    assert [x["amount_minor"] for x in result["rows"] if x["status"]=="new"]==[2,3,3]
    assert [x["date"] for x in result["rows"] if x["status"]=="new"]==[
       "2026-07-02","2026-08-06","2026-09-03"]
    assert result["statement_account"]["detected"] is True
    assert result["statement_account"]["verified"] is False
    confirmed=c.post(f"/api/imports/{result['id']}/confirm",json={})
    assert confirmed.status_code==200,confirmed.text
    assert confirmed.json()["inserted"]==3
    movements=c.get("/api/transactions").json()
    assert movements["total"]==3
    assert all(m["display_description"]=="Interessi sul saldo · BBVA" for m in movements["rows"])
    assert all(m["category_display"]=="Interessi e rendimenti" for m in movements["rows"])
    assert c.get("/api/dashboard").json()["total_eur_minor"]==50008
    repeat=preview(c,aid,pdf)
    assert repeat.status_code==200,repeat.text
    assert repeat.json().get("duplicate_upload") is True
    assert c.get("/api/transactions").json()["total"]==3


def test_two_bbva_accounts_same_parser_but_different_identity(c):
    first=create(c,"BBVA Persona A")
    second=create(c,"BBVA Persona B")
    p1=preview(c,first,make_pdf("1111"))
    assert p1.status_code==200,p1.text
    assert c.post(f"/api/imports/{p1.json()['id']}/confirm",json={}).status_code==200
    # Duplicate account identity must never route to a different person's account
    rejected=preview(c,second,make_pdf("1111"))
    assert rejected.status_code==409,rejected.text
    fresh=preview(c,second,make_pdf("2222"))
    assert fresh.status_code==200,fresh.text
    assert fresh.json()["counts"]["new"]==3
    assert c.post(f"/api/imports/{fresh.json()['id']}/confirm",json={}).status_code==200
    assert c.get("/api/transactions").json()["total"]==6


def test_bbva_pdf_wrong_provider_and_bad_reconciliation(c):
    other=create(c,"ING Demo","ING")
    rejected=preview(c,other,make_pdf("3333"))
    assert rejected.status_code==409
    bbva=create(c,"BBVA Demo")
    wrong=preview(c,bbva,make_pdf("4444",middle_amount="0,02"))
    assert wrong.status_code==200,wrong.text
    assert wrong.json()["reconciliation"]["balanced"] is False
    assert wrong.json()["reconciliation"]["difference_minor"]==-1
