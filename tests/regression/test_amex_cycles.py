"""American Express CSV import and automatic matching of the monthly bank debit (fictional data only)."""
import io

import pytest

from test_bulk_and_flows import account, client, tx  # noqa: F401

HEAD = "Data,Descrizione,Importo,Dettagli completi,Compare sul tuo estratto conto come,Indirizzo,Città/Stato,CAP,Paese,Riferimento,Categoria\n"


def amex_csv(rows):
    lines = [HEAD]
    for i, (d, desc, amount) in enumerate(rows):
        a = f"{abs(amount) / 100:.2f}".replace(".", ",")
        a = ("-" if amount < 0 else "") + a
        lines.append(f'{d},{desc},"{a}",,{desc},"VIA ROMA\n1",,20100,ITALY,\'AT26{i:016d}\',Misc\n')
    return "".join(lines).encode()


def make_cards(client):
    bank = account(client, kind="checking", mode="ledger", name="BBVA")
    amex = client.post("/api/accounts", json={"name": "Amex", "provider": "American Express", "kind": "amex",
        "currency": "EUR", "balance_mode": "ledger"}).json()["account_id"]
    return bank, amex


def import_amex(client, amex, content, name="activity.csv"):
    r = client.post("/api/imports/preview", data={"account_id": amex}, files={"file": (name, content, "text/csv")})
    assert r.status_code == 200, r.text
    b = r.json()
    assert not [x for x in b["rows"] if x["status"] == "review"], b["rows"][:3]
    c = client.post(f"/api/imports/{b['id']}/confirm", json={})
    assert c.status_code == 200, c.text
    return b, c.json()


# one cycle of invented merchants; the 'stamp' (2,00) posts on the cut-off day, the 25th charge belongs to the next cycle
ROWS = [
    ("09/12/2026", "ALFA MARKET MILANO", 1500),
    ("09/15/2026", "BETA FARMACIA ROMA", 2000),
    ("09/20/2026", "GAMMA CAFFE TORINO", 800),
    ("09/25/2026", "DELTA SHOP BOLOGNA", 4630),
    ("09/27/2026", "IMPOSTA DI BOLLO", 200),
    ("10/02/2026", "EPSILON BAR PISA", 1000),
    ("10/09/2026", "ADDEBITO IN C/C SALVO BUON FINE", -4500),
]


def test_amex_file_is_normalised_dates_and_signs(client):
    bank, amex = make_cards(client)
    import_amex(client, amex, amex_csv([("11/09/2026", "ALFA MARKET MILANO", 1234), ("11/10/2026", "ADDEBITO IN C/C SALVO BUON FINE", -1234)]))
    rows = {r["description"]: r for r in client.get(f"/api/transactions?limit=50&account_id={amex}").json()["rows"]}
    assert rows["ALFA MARKET MILANO"]["date"] == "2026-11-09"  # month-first, not 11 September
    assert rows["ALFA MARKET MILANO"]["amount_minor"] == -1234
    assert rows["ADDEBITO IN C/C SALVO BUON FINE"]["amount_minor"] == 1234


def test_cycle_matches_bank_debit_with_boundary_flex(client):
    bank, amex = make_cards(client)
    debit = tx(client, bank, "ADDEBITO AMERICAN EXPRESS", -4500, "2026-10-10")
    rows = ROWS
    _, res = import_amex(client, amex, amex_csv(rows))
    assert res["cards"]["exact"] == 1
    d = client.get(f"/api/transactions/{debit}/card-cycle").json()
    assert d["status"] == "exact" and d["count"] == 4 and d["items_total_minor"] == 4500
    descs = {i["description"] for i in d["items"]}
    assert "DELTA SHOP BOLOGNA" not in descs and "IMPOSTA DI BOLLO" in descs  # 46,30 belongs to the next cycle
    # no double counting: the lump-sum debit no longer counts, its itemised charges do
    assert client.get(f"/api/transactions/{debit}").json()["excluded_from_spending"] is True
    full = client.get("/api/transactions?limit=50").json()
    listed = {r["description"]: r for r in full["rows"]}
    # card purchases never show among the movements: only the bank debit does
    assert "ALFA MARKET MILANO" not in listed and "ADDEBITO IN C/C SALVO BUON FINE" not in listed
    assert full["total"] == 1
    # ...but the reconciled purchases feed the per-category totals (45,00 €, debit itself excluded)
    assert sum(full["expenses_by_category"]["EUR"].values()) == 4500
    only_card = client.get(f"/api/transactions?limit=50&account_id={amex}").json()
    assert any(r["description"] == "ALFA MARKET MILANO" for r in only_card["rows"])  # explicit filter shows them
    assert listed["ADDEBITO AMERICAN EXPRESS"]["card_cycle"]["count"] == 4
    assert listed["ADDEBITO AMERICAN EXPRESS"]["display_description"] == "American Express · 4 movimenti"


def test_bank_imported_after_card_and_idempotent(client):
    bank, amex = make_cards(client)
    import_amex(client, amex, amex_csv(ROWS))
    debit = tx(client, bank, "ADDEBITO AMERICAN EXPRESS", -4500, "2026-10-12")
    first = client.post("/api/cards/reconcile").json()
    second = client.post("/api/cards/reconcile").json()
    assert first["exact"] == second["exact"] == 1
    assert client.get(f"/api/transactions/{debit}/card-cycle").json()["count"] == 4


def test_unlink_restores_flags_and_is_not_recreated(client):
    bank, amex = make_cards(client)
    debit = tx(client, bank, "ADDEBITO AMERICAN EXPRESS", -4500, "2026-10-10")
    import_amex(client, amex, amex_csv(ROWS))
    cid = client.get(f"/api/transactions/{debit}/card-cycle").json()["id"]
    assert client.delete(f"/api/card-cycles/{cid}").status_code == 200
    assert client.get(f"/api/transactions/{debit}").json()["excluded_from_spending"] is False
    client.post("/api/cards/reconcile")
    assert client.get(f"/api/transactions/{debit}/card-cycle").status_code == 404


def test_unexplained_settlement_is_partial_and_touches_nothing(client):
    bank, amex = make_cards(client)
    debit = tx(client, bank, "ADDEBITO AMERICAN EXPRESS", -9999, "2026-10-10")
    rows = [("09/12/2026", "ALFA MARKET MILANO", 1500), ("10/09/2026", "ADDEBITO IN C/C SALVO BUON FINE", -9999)]
    _, res = import_amex(client, amex, amex_csv(rows))
    assert res["cards"]["partial"] == 1 and res["cards"]["exact"] == 0
    assert client.get(f"/api/transactions/{debit}").json()["excluded_from_spending"] is False


def test_amex_file_rejected_on_bank_account(client):
    bank, _ = make_cards(client)
    r = client.post("/api/imports/preview", data={"account_id": bank},
                    files={"file": ("a.csv", amex_csv(ROWS), "text/csv")})
    assert r.status_code == 422 and "American Express" in r.text


def test_payment_source_never_counts_as_net_worth(client):
    r = client.post("/api/accounts", json={"name": "Amex", "provider": "American Express", "kind": "amex",
        "currency": "EUR", "balance_mode": "ledger", "included": True})
    assert r.status_code == 200 and r.json()["included"] is False
    aid = r.json()["account_id"]
    assert client.patch(f"/api/accounts/{aid}", json={"included": True}).json()["included"] is False


def test_debit_on_other_real_account_than_declared_is_found(client):
    bbva = account(client, kind="checking", mode="ledger", name="BBVA")
    ing = account(client, kind="checking", mode="ledger", name="ING")
    amex = client.post("/api/accounts", json={"name": "Amex", "provider": "American Express", "kind": "amex",
        "currency": "EUR", "balance_mode": "ledger"}).json()["account_id"]
    assert client.put(f"/api/accounts/{amex}/funding", json={"funding_account_id": bbva}).status_code == 200
    debit = tx(client, ing, "AMERICAN EXPRESS ADDEBITO", -4500, "2026-10-10")
    import_amex(client, amex, amex_csv(ROWS))
    assert client.get(f"/api/transactions/{debit}/card-cycle").json()["count"] == 4


def test_deleting_amex_import_undo_and_account_with_cycles(client):
    bank, amex = make_cards(client)
    debit = tx(client, bank, "ADDEBITO AMERICAN EXPRESS", -4500, "2026-10-10")
    b, _ = import_amex(client, amex, amex_csv(ROWS))
    assert client.get(f"/api/transactions/{debit}").json()["excluded_from_spending"] is True
    r = client.delete(f"/api/imports/{b['id']}?mode=undo&confirm=true")
    assert r.status_code == 200, r.text
    assert r.json()["removed_transactions"] == 7
    assert client.get(f"/api/transactions/{debit}").json()["excluded_from_spending"] is False
    assert client.get(f"/api/transactions/{debit}/card-cycle").status_code == 404
    # re-import works again, then the whole card account can be deleted without errors
    import_amex(client, amex, amex_csv(ROWS))
    assert client.get(f"/api/transactions/{debit}/card-cycle").status_code == 200
    r = client.request("DELETE", f"/api/accounts/{amex}", json={"confirm_name": "Amex"})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/transactions/{debit}").json()["excluded_from_spending"] is False


def test_history_only_delete_keeps_cycles(client):
    bank, amex = make_cards(client)
    debit = tx(client, bank, "ADDEBITO AMERICAN EXPRESS", -4500, "2026-10-10")
    b, _ = import_amex(client, amex, amex_csv(ROWS))
    assert client.delete(f"/api/imports/{b['id']}?mode=history&confirm=true").status_code == 200
    assert client.get(f"/api/transactions/{debit}/card-cycle").json()["count"] == 4


def test_lump_sum_is_a_label_not_a_category_and_items_feed_charts(client):
    bank, amex = make_cards(client)
    debit = tx(client, bank, "ADDEBITO AMERICAN EXPRESS", -4500, "2026-10-10")
    import_amex(client, amex, amex_csv(ROWS))
    row = client.get(f"/api/transactions/{debit}").json()
    assert row["category"] == "American Express"
    item = client.get(f"/api/transactions/{debit}/card-cycle").json()["items"][0]
    assert client.patch(f"/api/transactions/{item['id']}", json={"category": "Alimentari"}).status_code == 200
    cats = {c["category"]: c["amount_minor"] for c in client.get("/api/analytics").json()["expenses_by_category_eur"]}
    assert "American Express" not in cats and cats["Alimentari"] > 0
    assert sum(cats.values()) == 4500  # purchases only; the 45,00 lump sum is not counted twice
    detail = client.get(f"/api/transactions/{debit}/card-cycle").json()
    assert any(i["category"] == "Alimentari" for i in detail["items"])
    unknown = client.get("/api/transactions?limit=100&category=Da%20classificare").json()["rows"]
    assert all(r["id"] != debit for r in unknown)
    cid = detail["id"]
    client.delete(f"/api/card-cycles/{cid}")
    assert client.get(f"/api/transactions/{debit}").json()["category"] in (None, "Da classificare")


def test_unclassified_card_purchases_are_reachable_from_the_category_filter(client):
    bank, amex = make_cards(client)
    tx(client, bank, "ADDEBITO AMERICAN EXPRESS", -4500, "2026-10-10")
    import_amex(client, amex, amex_csv(ROWS))
    cats = {c["category"]: c["amount_minor"] for c in client.get("/api/analytics").json()["expenses_by_category_eur"]}
    assert cats["Da classificare"] == 1500
    shown = client.get("/api/transactions?limit=100&category=Da%20classificare").json()
    assert sum(-r["amount_minor"] for r in shown["rows"] if not r["excluded_from_spending"]) == 1500  # same figure as the chart
    row = next(r for r in shown["rows"] if r["description"] == "ALFA MARKET MILANO")
    assert client.patch(f"/api/transactions/{row['id']}", json={"category": "Alimentari"}).status_code == 200
    assert client.get("/api/transactions?limit=100&category=Da%20classificare").json()["rows"] == []
    after = {c["category"] for c in client.get("/api/analytics").json()["expenses_by_category_eur"]}
    assert "Da classificare" not in after
