"""Conservative preprocessing of PayPal Italian activity CSVs.

Only merchant-facing settled purchases/refunds are shown for reconciliation.
Authorizations, pending funding legs and balance transfers are retained in the
original upload only (not booked as separate merchant transactions).
"""

from collections import Counter

from app.services.parsers.statement import norm


def normalize_paypal_export(headers, rows):
    """Convert a PayPal export to the common layout; None if not PayPal."""
    required = {"data", "nome", "tipo", "stato", "importo", "codice transazione"}
    if not required.issubset({norm(h) for h in headers}):
        return None
    keys = {norm(h): h for h in headers}

    def get(row, key):
        return str(row.get(keys[key], "")).strip()

    output = []
    skipped = Counter()
    seen = set()
    for row in rows:
        status = get(row, "stato").casefold()
        typ = get(row, "tipo").casefold()
        name = get(row, "nome")
        code = get(row, "codice transazione")
        if status != "completata":
            skipped["non completate"] += 1
            continue
        if (
            "autorizzazione" in typ
            or "trasferimento" in typ
            or "bonifico bancario" in typ
            or "credito acquirenti" in typ
        ):
            skipped["autorizzazioni e movimenti tecnici"] += 1
            continue
        if not name or name.casefold().startswith("paypal (europe)"):
            skipped["commerciante non identificabile"] += 1
            continue
        if code in seen:
            skipped["duplicati"] += 1
            continue
        seen.add(code)
        output.append({**row, "Nome commerciante": name, "Riferimento PayPal": code})
    # Use a distinct merchant column rather than PayPal's often-empty Descrizione.
    warnings = [
        "PayPal: solo pagamenti e rimborsi completati con commerciante identificato. "
        "Autorizzazioni, bonifici di finanziamento e trasferimenti tecnici esclusi "
        "per evitare duplicazioni.",
        "PayPal: associa i movimenti al conto reale soltanto dopo aver verificato "
        "importo e data; le fonti di pagamento non incrementano il patrimonio.",
        "Righe escluse: " + ", ".join(f"{k}: {v}" for k, v in sorted(skipped.items())),
    ]
    return list(headers) + ["Nome commerciante", "Riferimento PayPal"], output, warnings
