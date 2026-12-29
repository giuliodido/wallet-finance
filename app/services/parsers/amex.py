"""American Express: CSV normalisation and automatic reconciliation of the monthly bank debit.

Amex exports use US month-first dates and positive numbers for charges; the monthly settlement
("ADDEBITO IN C/C SALVO BUON FINE") is negative. We store charges as negative amounts (expenses) and the
settlement as positive, then match each settlement to the bank debit (exact amount, nearby date) and to the
exact set of charges it pays (FIFO with a small flexible boundary, because the statement cut-off and the
posting date of the last days do not always coincide)."""

import json
import re
from itertools import combinations

from sqlalchemy import select

from app.db.database import Account, Transaction
from app.db.models import AccountDetails, CardCycle, CardCycleItem, PaymentSourceLink
from app.services.parsers.money import StatementError, parse_money
from app.services.parsers.statement import norm

LABEL = "American Express"
IT = {"data", "descrizione", "importo", "riferimento"}
EN = {"date", "description", "amount", "reference"}
PAYMENT_RE = re.compile(
    r"addebito in c/?c|salvo buon fine|pagamento (ricevuto|carta)|payment (received|thank)|rimborso saldo|autopay",
    re.I,
)


def _amex_date(value):
    s = str(value).strip()
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", s)
    if not m:
        raise StatementError("Data Amex non valida: " + s)
    a, b, y = int(m[1]), int(m[2]), int(m[3])
    month, day = (b, a) if a > 12 else (a, b)  # Amex exports are month-first
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise StatementError("Data Amex non valida: " + s)
    return f"{y:04d}-{month:02d}-{day:02d}"


def normalize_amex_export(headers, rows):
    """Returns (headers, rows, warnings, mapping) or None when the file is not an Amex activity export."""
    keys = {norm(h): h for h in headers}
    names = set(keys)
    lang = IT if IT <= names else EN if EN <= names else None
    if not lang or not (
        {
            "compare sul tuo estratto conto come",
            "appears on your statement as",
            "dettagli completi",
            "extended details",
        }
        & names
    ):
        return None
    k = {f: keys[f] for f in lang}
    out = []
    for row in rows:
        if not any(str(v).strip() for v in row.values()):
            continue
        amount = parse_money(row.get(k["importo" if lang is IT else "amount"], ""))
        iso = _amex_date(row.get(k["data" if lang is IT else "date"], ""))
        signed = -amount  # charge (+) becomes expense (-); settlement (-) becomes credit (+)
        out.append(
            {
                **row,
                "Data operazione": iso,
                "Importo con segno": ("-" if signed < 0 else "")
                + f"{abs(signed) // 100}.{abs(signed) % 100:02d}",
            }
        )
    mapping = {
        "date": "Data operazione",
        "description": k["descrizione" if lang is IT else "description"],
        "amount": "Importo con segno",
        "reference": k["riferimento" if lang is IT else "reference"],
    }
    warnings = [
        "American Express: date lette come mese/giorno/anno e importi invertiti "
        "(spese in uscita, addebito mensile in c/c come pagamento della carta)."
    ]
    return list(headers) + ["Data operazione", "Importo con segno"], out, warnings, mapping


def _ref(tx):
    try:
        raw = json.loads(tx.source_details)
    except (ValueError, TypeError):
        return ""
    for key in ("Riferimento", "Reference"):
        if raw.get(key):
            return str(raw[key])
    return ""


def _sorted(items):
    return sorted(items, key=lambda t: (t.date, _ref(t), t.id))


def _solve(pool, target, flex_before=6, flex_after=8):
    """Smallest-disorder subset of `pool` (oldest first, values = charge amounts) that pays `target`.
    Mandatory prefix + a flexible boundary window solved exactly. Returns list of tx or None."""
    vals = [-t.amount_minor for t in pool]
    if not pool:
        return None
    total, j = 0, None
    for idx, v in enumerate(vals):
        total += v
        if total >= target:
            j = idx
            break
    if j is None:
        j = len(pool) - 1
    lo = max(0, j - flex_before)
    hi = min(len(pool), j + 1 + flex_after)
    must = sum(vals[:lo])
    need = target - must
    flex = list(range(lo, hi))
    default = set(range(lo, j + 1))
    best, best_cost = None, None
    for r in range(0, len(flex) + 1):
        for combo in combinations(flex, r):
            if sum(vals[i] for i in combo) == need:
                cost = len(default ^ set(combo))
                if best_cost is None or cost < best_cost:
                    best, best_cost = combo, cost
    if best is None:
        return None
    chosen = list(range(0, lo)) + list(best)
    return [pool[i] for i in chosen] if chosen else None


def _find_items(pool, target):
    pool = _sorted(pool)
    starts = [0] + [i for i in range(1, len(pool)) if pool[i].date != pool[i - 1].date]
    for i in starts[:80]:
        found = _solve(pool[i:], target)
        if found:
            return found
    return None


def _bank_candidates(db, card_id, payment):
    funding = db.get(PaymentSourceLink, card_id)
    taken = {c.bank_tx_id for c in db.scalars(select(CardCycle)) if c.bank_tx_id}
    rows = db.scalars(
        select(Transaction).where(
            Transaction.amount_minor == -payment.amount_minor, Transaction.currency == payment.currency
        )
    ).all()
    out = []
    for b in rows:
        acc = db.get(Account, b.account_id)
        if not acc or acc.is_virtual or b.id in taken or abs((b.date - payment.date).days) > 7:
            continue
        if funding and b.account_id != funding.funding_account_id:
            continue
        out.append(b)
    if funding and not out:  # the debit may hit another real account than the declared one
        out = [
            b
            for b in rows
            if (a := db.get(Account, b.account_id))
            and not a.is_virtual
            and b.id not in taken
            and abs((b.date - payment.date).days) <= 7
        ]
    marked = [b for b in out if re.search(r"american express|amex", b.description, re.I)]
    pick = marked or out
    return pick[0] if len(pick) == 1 else None


def apply_flags(db, cycle):
    """Itemised card charges count as spending; the lump-sum bank debit stops counting (no double count)."""
    if cycle.status != "exact" or not cycle.bank_tx_id:
        return
    bank = db.get(Transaction, cycle.bank_tx_id)
    if not bank.category or bank.category == "Da classificare":
        bank.category = LABEL  # a label, not a spending category: the lump sum is excluded from every total
    if cycle.flags_applied:
        return
    for it in db.scalars(select(CardCycleItem).where(CardCycleItem.cycle_id == cycle.id)):
        tx = db.get(Transaction, it.tx_id)
        tx.excluded_from_spending = False
        tx.reconciliation_status = "card_cycle"
    bank.excluded_from_spending = True
    bank.reconciliation_status = "linked_card"
    pay = db.get(Transaction, cycle.payment_tx_id)
    pay.excluded_from_spending = True
    cycle.flags_applied = True


def revert_flags(db, cycle):
    """Undo the exclusion flags set by a reconciled card cycle."""
    if not cycle.flags_applied:
        return
    for it in db.scalars(select(CardCycleItem).where(CardCycleItem.cycle_id == cycle.id)):
        tx = db.get(Transaction, it.tx_id)
        tx.excluded_from_spending = True
        tx.reconciliation_status = "unmatched"
    if cycle.bank_tx_id:
        bank = db.get(Transaction, cycle.bank_tx_id)
        bank.excluded_from_spending = False
        bank.reconciliation_status = "unmatched"
        if bank.category == LABEL:
            bank.category = None
    cycle.flags_applied = False


def reconcile_cards(db):
    """Idempotent. Never deletes or edits source rows beyond the reversible flags above."""
    summary = {"exact": 0, "partial": 0, "new": 0}
    cards = [
        a
        for a, d in db.execute(
            select(Account, AccountDetails).join(
                AccountDetails, Account.account_id == AccountDetails.account_id
            )
        )
        if d.kind == "amex"
    ]
    for card in cards:
        txs = _sorted(db.scalars(select(Transaction).where(Transaction.account_id == card.account_id)))
        payments = [t for t in txs if t.amount_minor > 0 and PAYMENT_RE.search(t.description)]
        payment_ids = {p.id for p in payments}
        existing = {
            c.payment_tx_id: c
            for c in db.scalars(select(CardCycle).where(CardCycle.card_account_id == card.account_id))
        }
        consumed = set()
        for c in existing.values():
            if c.status == "exact":
                consumed |= {
                    i.tx_id for i in db.scalars(select(CardCycleItem).where(CardCycleItem.cycle_id == c.id))
                }
        for pay in payments:
            cyc = existing.get(pay.id)
            if cyc and cyc.status == "dismissed":
                continue
            if cyc and cyc.status == "exact":
                if not cyc.bank_tx_id:
                    bank = _bank_candidates(db, card.account_id, pay)
                    if bank:
                        cyc.bank_tx_id = bank.id
                apply_flags(db, cyc)
                summary["exact"] += 1
                continue
            bank = _bank_candidates(db, card.account_id, pay)
            pool = [t for t in txs if t.id not in payment_ids and t.id not in consumed and t.date <= pay.date]
            items = _find_items(pool, pay.amount_minor)
            if cyc is None:
                cyc = CardCycle(
                    card_account_id=card.account_id, payment_tx_id=pay.id, amount_minor=pay.amount_minor
                )
                db.add(cyc)
                summary["new"] += 1
            cyc.bank_tx_id = bank.id if bank else cyc.bank_tx_id
            if items:
                cyc.status = "exact"
                cyc.item_count = len(items)
                cyc.period_start = min(t.date for t in items)
                cyc.period_end = max(t.date for t in items)
                db.flush()
                for t in items:
                    db.add(CardCycleItem(cycle_id=cyc.id, tx_id=t.id))
                consumed |= {t.id for t in items}
                apply_flags(db, cyc)
                summary["exact"] += 1
            else:
                cyc.status = "partial"
                summary["partial"] += 1
    db.commit()
    return summary


def cycle_for_tx(db, tx_id):
    """Return the card cycle linked to a transaction, or None."""
    c = db.scalar(
        select(CardCycle).where((CardCycle.bank_tx_id == tx_id) | (CardCycle.payment_tx_id == tx_id))
    )
    if c:
        return c
    item = db.scalar(select(CardCycleItem).where(CardCycleItem.tx_id == tx_id))
    return db.get(CardCycle, item.cycle_id) if item else None


def drop_cycles(db, tx_ids=(), card_account_id=None):
    """Removes card settlements touching these transactions (or this card account) BEFORE the rows are
    deleted, restoring the spending flags of the surviving bank debit / purchases. Safe to call repeatedly."""
    tx_ids = list(tx_ids)
    ids = set()
    if card_account_id:
        ids |= {
            c.id for c in db.scalars(select(CardCycle).where(CardCycle.card_account_id == card_account_id))
        }
    if tx_ids:
        ids |= {
            c.id
            for c in db.scalars(
                select(CardCycle).where(
                    CardCycle.payment_tx_id.in_(tx_ids) | CardCycle.bank_tx_id.in_(tx_ids)
                )
            )
        }
        ids |= {i.cycle_id for i in db.scalars(select(CardCycleItem).where(CardCycleItem.tx_id.in_(tx_ids)))}
    for cid in ids:
        c = db.get(CardCycle, cid)
        if c is None:
            continue
        revert_flags(db, c)
        for it in db.scalars(select(CardCycleItem).where(CardCycleItem.cycle_id == cid)):
            db.delete(it)
        db.flush()
        db.delete(c)
    db.flush()
    return len(ids)
