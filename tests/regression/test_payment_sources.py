"""Regression tests for virtual payment sources and Italian PayPal activity CSV."""
from datetime import date
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from app.db.database import Base
from app.db.models import AccountDetails, PaymentSourceLink
from app.schemas import AccountInput, FundingAccountInput
from app.routes.accounts import create_account, set_payment_funding
from app.routes.analytics import dashboard
from app.services.parsers.paypal import normalize_paypal_export
from app.services.categories import merchant_key, short_description


def test_virtual_sources_never_change_wealth():
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        real=create_account(AccountInput(name="ING",provider="ING",opening_balance_minor=100000),user={},db=db)
        virtual=create_account(AccountInput(name="PayPal",provider="PayPal",kind="paypal"),user={},db=db)
        amex=create_account(AccountInput(name="American Express",provider="American Express",kind="amex"),user={},db=db)
        set_payment_funding(virtual["account_id"],FundingAccountInput(funding_account_id=real["account_id"]),user={},db=db)
        assert db.get(PaymentSourceLink,virtual["account_id"]).funding_account_id==real["account_id"]
        result=dashboard(user={},db=db)
        assert result["total_eur_minor"]==100000
        assert result["complete"]
        assert len(result["accounts"])==1  # payment methods are not net-worth accounts


def test_paypal_rows_filter_authorizations_and_funding():
    headers=["Data","Nome","Tipo","Stato","Importo","Codice transazione","Valuta"]
    def row(name,kind,status,amount,code):
        return dict(zip(headers,["03/01/2026",name,kind,status,amount,code,"EUR"]))
    rows=[row("Redcare S.R.L","Autorizzazione generica","In sospeso","-98,91","a"),
          row("Redcare S.R.L","Pagamento Express Checkout","Completata","-98,91","b"),
          row("","Bonifico bancario sul conto PayPal","In sospeso","98,91","c"),
          row("Redcare S.R.L","Autorizzazione generica","Completata","-98,91","a"),
          row("Redcare S.R.L","Pagamento Express Checkout","Completata","-98,91","b")]
    new_headers,kept,warnings=normalize_paypal_export(headers,rows)
    assert len(kept)==1
    assert kept[0]["Nome commerciante"]=="Redcare S.R.L"
    assert "Nome commerciante" in new_headers
    assert warnings


def test_ing_direct_debit_merchant_key():
    first="Addebito SDD CORE Scad. 15/10/2026 Imp. 388.18 Creditor id. IT10ZZZ000008172050968 BMW Bank GmbH"
    second="Addebito SDD CORE Scad. 15/09/2026 Imp. 388.18 Creditor id. IT10ZZZ000008172050968 BMW Bank GmbH"
    assert merchant_key(first)==merchant_key(second)=="bmw bank gmbh"
    assert short_description(first)=="BMW Bank GmbH"
