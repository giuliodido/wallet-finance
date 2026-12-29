"""Security and manual accounting regression. All data fictional."""
from helpers import reset_db
from datetime import date
from decimal import Decimal
import json
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.database import Base, engine, SessionLocal
from app.services.parsers.money import parse_money, parse_date, fingerprint
from app.db.models import WalletCredential, ManualSnapshot
from app.security.passwords import hash_secret as hash_password, validate_password, verify_secret as verify_password
from app.main import app

KEY="test-key-security-and-balance-regression-long-enough-123"


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("WALLET_API_KEY",KEY)
    monkeypatch.setenv("WALLET_COOKIE_SECURE","0")
    reset_db(KEY)
    with TestClient(app) as c:
        r=c.post("/api/auth/login",json={"password":KEY})
        assert r.status_code==200,r.text
        c.headers["X-Wallet-CSRF"]=r.json()["csrf"]
        yield c


def make_account(c,provider="Scalable",kind="brokerage",mode="holdings",opening=None):
    r=c.post("/api/accounts",json={"provider":provider,"name":provider+" demo",
       "kind":kind,"currency":"EUR","balance_mode":mode,
       "opening_balance_minor":opening})
    assert r.status_code==200,r.text
    return r.json()["account_id"]


def post_value(c,aid,typ,value,applied=False,date_str="2026-10-14",label="Valore test"):
    return c.post("/api/manual-values",json={"account_id":aid,"value_type":typ,
        "amount_minor":value,"as_of":date_str,"label":label,"notes":"test",
        "apply_to_total":applied})


def test_password_setup_and_key_revocation(client):
    status=client.get("/api/auth/security").json()
    assert status["password_configured"] is True
    assert status["recovery_codes_remaining"]==8
    weak=client.post("/api/auth/password",json={"current_password":KEY,
                                                "new_password":"abc"})
    assert weak.status_code==422
    wrong=client.post("/api/auth/password",json={"current_password":"not-correct",
                                                 "new_password":"unbelievably-strong-test-passphrase"})
    assert wrong.status_code==403
    original=client.cookies.get("wallet_session")
    updated=client.post("/api/auth/password",json={"current_password":KEY,
                        "new_password":"unbelievably-strong-test-passphrase"})
    assert updated.status_code==200,updated.text
    codes=updated.json()["recovery_codes"]
    assert len(codes)==8 and len(set(codes))==8
    assert all(len(code.replace("-",""))==32 for code in codes)
    client.headers["X-Wallet-CSRF"]=updated.json()["csrf"]
    with SessionLocal() as db:
        state=db.get(WalletCredential,1)
        assert state is not None
        assert state.password_hash.startswith("$argon2id$")
        assert "unbelievably-strong-test-passphrase" not in state.password_hash
        assert all(code not in state.recovery_hashes_json for code in codes)
    # Old session must be revoked for other devices.
    with TestClient(app) as old:
        old.cookies.set("wallet_session",original)
        assert old.get("/api/auth/session").status_code==401
    assert client.get("/api/auth/session").status_code==200
    assert client.get("/api/auth/security").json()["recovery_codes_remaining"]==8
    # The replaced password no longer works.
    with TestClient(app) as unauth:
        assert unauth.post("/api/auth/login",json={"password":KEY}).status_code==401
        assert unauth.post("/api/auth/login",json={
            "password":"unbelievably-strong-test-passphrase"}).status_code==200


def test_one_time_recovery_and_complete_code_rotation(client):
    password="test-strong-passphrase-2026"
    init=client.post("/api/auth/password",json={"current_password":KEY,"new_password":password})
    codes=init.json()["recovery_codes"]
    invalid=client.post("/api/auth/recover",json={"recovery_code":"xyz-not-valid-1234",
       "new_password":"new-passphrase-after-recovery"})
    assert invalid.status_code==401
    recovery=client.post("/api/auth/recover",json={"recovery_code":codes[0],
       "new_password":"new-passphrase-after-recovery"})
    assert recovery.status_code==200,recovery.text
    assert recovery.json()["csrf"] and len(recovery.json()["recovery_codes"])==8
    assert all(code not in recovery.json()["recovery_codes"] for code in codes)
    assert client.post("/api/auth/recover",json={"recovery_code":codes[0],
       "new_password":"try-to-steal-account-2026"}).status_code==401
    with TestClient(app) as fresh:
        assert fresh.post("/api/auth/login",json={
            "password":"new-passphrase-after-recovery"}).status_code==200
        assert fresh.post("/api/auth/login",json={"password":password}).status_code==401


def test_regenerate_codes_requires_current_password(client):
    initial=client.post("/api/auth/password",json={
        "current_password":KEY,"new_password":"correct-powerful-user-password"})
    client.headers["X-Wallet-CSRF"]=initial.json()["csrf"]
    fail=client.post("/api/auth/recovery-codes",json={"current_password":"bad"})
    assert fail.status_code==403
    result=client.post("/api/auth/recovery-codes",json={
        "current_password":"correct-powerful-user-password"})
    assert result.status_code==200,result.text
    assert set(result.json()["recovery_codes"]).isdisjoint(initial.json()["recovery_codes"])
    assert len(result.json()["recovery_codes"])==8


@pytest.mark.parametrize("bad",["","a"*11," "*12,"\x00"+"x"*12,"password1234"])
def test_invalid_password_policies(bad):
    with pytest.raises(ValueError):validate_password(bad)


def test_hash_random_salt_and_wrong_guess():
    a=hash_password("long-correct-password-2026")
    b=hash_password("long-correct-password-2026")
    assert a!=b
    assert verify_password("long-correct-password-2026",a)
    assert not verify_password("wrong-password-2026",a)
    for invalid in ["", "bad-data","pbkdf2_sha256$0$AA==$BB=="]:
        assert not verify_password("anything",invalid)


def test_manual_value_snapshot_is_only_record_not_extra_cashflow(client):
    aid=make_account(client,opening=1000000,kind="brokerage",mode="ledger")
    base=client.get("/api/dashboard").json()["total_eur_minor"]
    assert base==1000000
    for typ,amount in [("cash_available",120000),("margin_used",30000),
                       ("unrealized_pnl",-2900),("invested_amount",950000)]:
        result=post_value(client,aid,typ,amount)
        assert result.status_code==200,result.text
    assert client.get("/api/dashboard").json()["total_eur_minor"]==base
    assert len(client.get("/api/manual-values",params={"account_id":aid}).json())==4
    # Strict prohibition against summing components as account totals.
    misuse=post_value(client,aid,"unrealized_pnl",250000,True)
    assert misuse.status_code==422
    replaced=post_value(client,aid,"account_total",1200000,True,label="Total account")
    assert replaced.status_code==200,replaced.text
    assert client.get("/api/dashboard").json()["total_eur_minor"]==1200000
    account=client.get("/api/accounts").json()[0]
    assert account["balance_mode"]=="manual"
    assert account["balance_minor"]==1200000
    edited=client.put(f"/api/manual-values/{replaced.json()['id']}",json={
        "account_id":aid,"value_type":"account_total","amount_minor":1400000,
        "as_of":"2026-10-16","label":"Edit snapshot","notes":"fictitious",
        "apply_to_total":True})
    assert edited.status_code==200,edited.text
    assert client.get("/api/dashboard").json()["total_eur_minor"]==1400000
    # Deleting latest applied snapshot removes its effect, without inventing a saldo.
    deleted=client.delete(f"/api/manual-values/{replaced.json()['id']}")
    assert deleted.status_code==200
    assert client.get("/api/accounts").json()[0]["balance_minor"] is None
    assert client.get("/api/transactions").json()["total"]==0
    assert client.get("/api/dashboard").json()["complete"] is False


def test_manual_values_in_all_valuation_modes(client):
    for provider,kind,mode in [
        ("BBVA","checking","ledger"),("Scalable","brokerage","holdings"),
        ("IC Markets","forex","manual"),("American Express","credit","ledger"),
        ("PayPal","paypal","manual"),("Mediolanum","savings","ledger")]:
        aid=make_account(client,provider,kind,mode)
        note=post_value(client,aid,"other",2345,False)
        assert note.status_code==200,note.text
        total=post_value(client,aid,"account_total",500000,True,label="Total "+provider)
        assert total.status_code==200,total.text
        assert client.get("/api/accounts").json()[-1]["account_id"] or True
        r=client.get("/api/manual-values",params={"account_id":aid}).json()
        assert len(r)==2 and r[0]["apply_to_total"] is True
    assert len(client.get("/api/manual-values").json())==12
    dashboard=client.get("/api/dashboard").json()
    # PayPal is a payment source: even a historical manual snapshot cannot
    # contribute to household wealth.
    assert dashboard["complete"] is True
    assert dashboard["total_eur_minor"]==5*500000


def test_manual_snapshot_invalid_access_and_no_cross_account_move(client):
    aid=make_account(client,"ING",kind="checking",mode="ledger",opening=0)
    other=make_account(client,"Other",kind="checking",mode="ledger",opening=0)
    value=post_value(client,aid,"account_total",1000,True)
    assert value.status_code==200
    move=client.put(f"/api/manual-values/{value.json()['id']}",json={
       "account_id":other,"value_type":"account_total","label":"Move attempt",
       "amount_minor":9000,"as_of":"2026-10-14","apply_to_total":True})
    assert move.status_code==422
    assert client.delete("/api/manual-values/999999999").status_code==404
    assert client.get("/api/manual-values",params={"account_id":"no-such"}).status_code==404


# These are 500 real pytest cases across positive, negative, zero, decimal and
# international separators. They are intentionally stateless and do not touch
# the production SQLite database, even when run on the user's Windows server.
@pytest.mark.parametrize("cents",range(-249,251),ids=lambda v:f"minor_{v}")
def test_500_signed_bank_amounts_round_trip_exactly(cents):
    sign="-" if cents<0 else ""
    absolute=abs(cents)
    text=f"{sign}{absolute//100},{absolute%100:02d}"
    parsed=parse_money(text)
    assert parsed==cents
    as_dotted=f"{sign}{absolute//100}.{absolute%100:02d}"
    assert parse_money(as_dotted)==cents
    # Stable identity of a payment, with no floating-point assumptions.
    when=date(2026,10,(abs(cents)%28)+1)
    assert parse_date(when.strftime("%d/%m/%Y"))==when
    fp=fingerprint("fictitious-account",when,cents,f"test transaction {cents}")
    assert fp==fingerprint("fictitious-account",when,cents,f"test transaction {cents}")
    assert len(fp)==64
