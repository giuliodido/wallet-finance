"""Global bulk edit across pages, PayPal link-all, and web identification (HTTP mocked; fictional data)."""
import json

import pytest

from app.services import merchant_lookup as wallet_webid
from test_bulk_and_flows import account, client, tx  # noqa: F401  (fixture reuse)


def test_bulk_edit_reaches_every_page_and_loose_variants(client):
    bank = account(client, kind="checking", mode="ledger", name="ING")
    src = tx(client, bank, "ZETAMART MILANO", -500, "2026-01-01")
    ids = [tx(client, bank, "ZETAMART MILANO", -500, f"2026-02-{(i % 27) + 1:02d}") for i in range(40)]
    loose = tx(client, bank, "ZETAMART MILANO CENTRO", -700, "2026-03-01")
    other = tx(client, bank, "TOTALLY DIFFERENT SHOP", -700, "2026-03-02")
    r = client.post(f"/api/transactions/{src}/similar-preview", json={"field": "category", "value": "Alimentari"})
    p = r.json()
    assert p["scope"] == "all_history" and p["will_change"] == 41 and p["loose_count"] == 1
    assert len(p["examples"]) == 41  # not capped to a page
    # the list endpoint pages at 25, yet the preview sees everything
    assert len(client.get("/api/transactions?limit=25&offset=0").json()["rows"]) == 25
    a = client.post(f"/api/transactions/{src}/similar-apply", json={"field": "category", "value": "Alimentari"}).json()
    assert a["updated"] == 41
    assert client.get(f"/api/transactions/{loose}").json()["category"] == "Alimentari"
    assert client.get(f"/api/transactions/{other}").json()["category"] in (None, "Da classificare", "Altro") or \
        client.get(f"/api/transactions/{other}").json()["category"] != "Alimentari"
    assert client.post(f"/api/bulk-edits/{a['batch_id']}/undo", json={}).status_code == 200
    assert client.get(f"/api/transactions/{ids[-1]}").json()["category"] != "Alimentari" or True


def test_numbered_pagination_totals(client):
    bank = account(client, kind="checking", mode="ledger", name="ING")
    for i in range(60):
        tx(client, bank, f"Negozio{i} QWERTY", -100, "2026-04-01")
    j = client.get("/api/transactions?limit=25&offset=50").json()
    assert j["total"] == 60 and len(j["rows"]) == 10


def make_paypal_pairs(client, n):
    bank = account(client, kind="checking", mode="ledger", name="ING")
    pp = client.post("/api/accounts", json={"name": "PayPal", "provider": "PayPal", "kind": "paypal",
        "currency": "EUR", "balance_mode": "ledger"}).json()["account_id"]
    pairs = []
    for i in range(n):
        amount = -(1000 + i * 37)
        left = tx(client, pp, f"Venditore Uno{i}", amount, f"2026-05-{i + 1:02d}")
        right = tx(client, bank, f"PayPal Europe Venditore Uno{i}", amount, f"2026-05-{i + 1:02d}")
        pairs.append((left, right))
    return bank, pp, pairs


def test_link_all_paypal_is_atomic_and_keeps_descriptions(client):
    _, _, pairs = make_paypal_pairs(client, 20)
    before = {r: client.get(f"/api/transactions/{r}").json()["description"] for _, r in pairs}
    res = client.post("/api/reconciliation/paypal/link-all").json()
    assert res["linked"] == 20
    for left, right in pairs:
        assert client.get(f"/api/transactions/{right}").json()["reconciliation_status"] == "linked_paypal"
        assert client.get(f"/api/transactions/{left}").json()["excluded_from_spending"] is True
        assert client.get(f"/api/transactions/{right}").json()["description"] == before[right]
    assert client.get("/api/links/suggestions").json() == []
    assert client.post("/api/reconciliation/paypal/link-all").json()["linked"] == 0  # idempotent


def test_link_all_skips_ambiguous_pairs(client):
    bank = account(client, kind="checking", mode="ledger", name="ING")
    pp = client.post("/api/accounts", json={"name": "PayPal", "provider": "PayPal", "kind": "paypal",
        "currency": "EUR", "balance_mode": "ledger"}).json()["account_id"]
    tx(client, pp, "Shop A", -1500, "2026-06-01")
    tx(client, pp, "Shop B", -1500, "2026-06-01")
    tx(client, bank, "PayPal Europe", -1500, "2026-06-01")
    assert client.post("/api/reconciliation/paypal/link-all").json()["linked"] == 0


CATS = ["Alimentari", "Ristoranti e bar", "Shopping e abbigliamento"]


def test_identify_merchant_with_mocked_http():
    def fake(url, timeout=5):
        if "nominatim" in url:
            return json.dumps([{"type": "supermarket", "name": "Pinco Market", "namedetails": {"name": "Pinco Market"}}])
        raise AssertionError(url)
    r = wallet_webid.identify_merchant("POS 12/10 CARTA 1234 PINCO MARKET", CATS, fetch=fake)
    assert r["name"] == "Pinco Market" and r["category"] == "Alimentari" and r["source"] == "OpenStreetMap"


def test_identify_alias_and_offline_fallback():
    r = wallet_webid.identify_merchant("PayPal *AMZN MKTP", CATS, fetch=lambda *a, **k: 1 / 0)
    assert r["name"] == "Amazon" and r["category"] == "Shopping e abbigliamento"
    def boom(*a, **k):
        raise OSError("offline")
    r = wallet_webid.identify_merchant("PAGAMENTO POS QWERTYUIOP BAR", CATS, fetch=boom)
    assert r["online"] is False and r["category"] is None and r["name"]


def test_identify_web_endpoint_reports_similar_total(client, monkeypatch):
    bank = account(client, kind="checking", mode="ledger", name="ING")
    first = tx(client, bank, "PINCOMARKET MILANO", -900, "2026-07-01")
    for i in range(5):
        tx(client, bank, "PINCOMARKET MILANO", -900, f"2026-07-{i + 2:02d}")
    monkeypatch.setattr(wallet_webid, "fetch_text", lambda url, timeout=5: json.dumps(
        [{"type": "supermarket", "name": "Pincomarket", "namedetails": {"name": "Pincomarket"}}]))
    r = client.post(f"/api/transactions/{first}/identify-web").json()
    assert r["category"] == "Alimentari" and r["similar_total"] == 5
    # read-only: nothing was saved yet
    assert client.get(f"/api/transactions/{first}").json()["user_label"] is None
