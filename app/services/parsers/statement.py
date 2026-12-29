"""Financial import engine v3: safe ledger classification, generic documents, and stable dedupe.

Privacy: it runs locally and never sends user files to the network.
The original document bytes are NOT stored, only parsed rows/metadata in SQLite.
"""

from __future__ import annotations

import csv
import json
import re
import unicodedata
from collections import Counter
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path

import pandas as pd
from sqlalchemy import select

from app.db.database import Transaction
from app.services.parsers.money import StatementError, fingerprint, parse_date, parse_money

ALIASES = {
    "date": (
        "data contabile",
        "data operazione",
        "booking date",
        "data registrazione",
        "data movimento",
        "data contabilizzazione",
        "completed date",
        "transaction date",
        "date",
        "data",
        "fecha",
        "datum",
    ),
    "value_date": ("data valuta", "value date", "valuta data"),
    "description": (
        "descrizione operazione",
        "descrizione movimento",
        "descrizione estesa",
        "parola chiave",
        "transaction description",
        "payment details",
        "description",
        "descrizione",
        "dettagli",
        "dettaglio",
        "concepto",
        "beneficiario",
        "merchant",
        "name",
        "causale",
        "operazione",
        "details",
    ),
    "amount": (
        "importo",
        "amount",
        "net",
        "total",
        "importo eur",
        "importo euro",
        "ammontare",
        "importo netto",
        "importo movimento",
        "signed amount",
        "valore",
    ),
    "credit": ("entrate", "accrediti", "accredito", "credit", "credits", "money in", "income", "deposit"),
    "debit": ("uscite", "addebiti", "addebito", "debit", "debits", "money out", "expense", "withdrawal"),
    "currency": ("valuta", "currency", "divisa", "moneta", "ccy", "iso currency"),
    "running_balance": (
        "disponibile",
        "saldo eur",
        "saldo disponibile",
        "saldo progressivo",
        "balance after",
        "balance",
        "running balance",
        "available balance",
    ),
    "notes": ("osservazioni", "note", "informazioni aggiuntive", "memo"),
    "movement_type": ("movimento", "tipo movimento", "transaction type", "tipo operazione"),
    "reference": (
        "transaction id",
        "transactionid",
        "id transazione",
        "identificativo operazione",
        "reference",
        "riferimento",
        "transaction reference",
    ),
    "status": ("status", "state", "stato", "payment status"),
}
# Match ONLY the complete bank row description, never a mere substring. Interest notes
# like "accredito a fronte del saldo mensile" are actual transactions.
SUMMARY_DESCRIPTIONS = {
    "saldo iniziale": "opening",
    "saldo finale": "closing",
    "saldo di apertura": "opening",
    "saldo di chiusura": "closing",
    "saldo precedente": "opening",
    "saldo inizio trimestre": "opening",
    "saldo fine trimestre": "closing",
    "saldo inizio periodo": "opening",
    "saldo fine periodo": "closing",
    "opening balance": "opening",
    "closing balance": "closing",
    "initial balance": "opening",
    "final balance": "closing",
}
FAILED_STATES = {
    "pending",
    "failed",
    "cancelled",
    "canceled",
    "rejected",
    "declined",
    "denied",
    "reversed",
    "uncompleted",
    "in progress",
}
MAX_ROWS = 5000
MAX_BYTES = 10 * 1024 * 1024


def norm(s):
    """Normalise a header or description for comparison."""
    value = unicodedata.normalize("NFKD", str(s or ""))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def suggested(headers):
    """Suggest a column mapping from known header aliases."""
    found = {norm(col): col for col in headers if str(col).strip()}
    results = {}
    for key, values in ALIASES.items():
        for value in values:
            if norm(value) in found:
                results[key] = found[norm(value)]
                break
    return results


def has_required(mapping):
    """Return True if the mapping covers date, description and amount."""
    return bool(
        mapping.get("date")
        and mapping.get("description")
        and (mapping.get("amount") or mapping.get("credit") or mapping.get("debit"))
    )


def is_balance_summary(description):
    """Return the balance summary type of a description, if any."""
    return SUMMARY_DESCRIPTIONS.get(norm(description))


def clean_headers(header_cells):
    """Produce unique, non-empty column names."""
    labels = []
    counts = Counter()
    for i, cell in enumerate(header_cells):
        name = re.sub(r"\s+", " ", str(cell or "").strip())
        if not name or name.lower() in {"nan", "none", "unnamed"}:
            name = "Colonna " + str(i + 1)
        counts[norm(name)] += 1
        if counts[norm(name)] > 1:
            name = f"{name} [{counts[norm(name)]}]"
        labels.append(name)
    return labels


def frame_rows(frame, max_rows=MAX_ROWS):
    """Convert a data frame to headers and row dictionaries. Raises StatementError."""
    if len(frame) > max_rows:
        raise StatementError(f"File troppo lungo: massimo {max_rows:,} righe per caricamento")
    headers = clean_headers(frame.columns.tolist())
    frame = frame.copy()
    frame.columns = headers
    rows = []
    for row in frame.to_dict("records"):
        values = {}
        for key, value in row.items():
            if pd.isna(value):
                value = ""
            values[key] = re.sub(r"\s+", " ", str(value).strip())
        if any(v for v in values.values()):
            rows.append(values)
    return headers, rows


def _read_excel(blob):
    if not blob.startswith(b"PK"):
        raise StatementError("Excel non valido o danneggiato")
    try:
        excel = pd.ExcelFile(BytesIO(blob))
        selected = []
        warnings = []
        for sheet_name in excel.sheet_names[:16]:
            data = pd.read_excel(excel, sheet_name=sheet_name, header=None, dtype=str, keep_default_na=False)
            if data.empty:
                continue
            header_idx = None
            for i in range(min(len(data), 40)):
                h = clean_headers(data.iloc[i].tolist())
                if has_required(suggested(h)):
                    header_idx = i
                    break
            if header_idx is None:
                # Generic bank with unknown headers: choose a plausible populated
                # header in front of data, rather than displaying Unnamed: 0 and no rows.
                for i in range(min(len(data) - 1, 40)):
                    candidate = [str(c).strip() for c in data.iloc[i].tolist()]
                    nxt = [str(c).strip() for c in data.iloc[i + 1].tolist()]
                    if sum(bool(x) for x in candidate) >= 3 and sum(bool(x) for x in nxt) >= 3:
                        header_idx = i
                        warnings.append(
                            f"Foglio '{sheet_name}': intestazioni non riconosciute; verifica le colonne manualmente."
                        )
                        break
            if header_idx is None:
                warnings.append(f"Foglio '{sheet_name}' privo di tabella riconoscibile.")
                continue
            frame = data.iloc[header_idx + 1 :].copy()
            frame.columns = clean_headers(data.iloc[header_idx].tolist())
            headers, rows = frame_rows(frame)
            # BBVA "Ultime transazioni": one spreadsheet covering the full
            # selected period, not only quarterly PDF statements.
            columns = {norm(h): h for h in headers}
            bbva_layout = norm(sheet_name) == "informe bbva" and {
                "parola chiave",
                "osservazioni",
                "data valuta",
                "disponibile",
                "importo",
                "movimento",
                "data",
            } <= set(columns)
            if bbva_layout:
                note_column = columns["osservazioni"]
                for item in rows:
                    # A bank may export the full PAN in its observation column.
                    # Never persist that sensitive number in transaction raw JSON.
                    item[note_column] = re.sub(
                        r"(?<!\d)\d{13,19}(?!\d)",
                        lambda match: "Carta •••• " + match.group()[-4:],
                        item.get(note_column, ""),
                    )
                warnings.append(
                    "BBVA Ultime transazioni: date contabili, importi e saldo disponibile rilevati; "
                    "numeri completi delle carte oscurati per sicurezza. Verifica conto e anteprima."
                )
            if rows:
                selected.append((sheet_name, headers, rows))
        if not selected:
            raise StatementError(
                "Nessuna tabella di movimenti trovata nei fogli Excel. Controlla il file e le intestazioni."
            )
        first_headers = selected[0][1]
        result = []
        for sheet_name, headers, rows in selected:
            if headers != first_headers:
                # Never silently drop other sheets or combine mismatched definitions.
                raise StatementError(
                    "Il file contiene fogli con schemi diversi. Esporta un foglio per file per non perdere transazioni."
                )
            result.extend(rows)
        if len(result) > MAX_ROWS:
            raise StatementError("Sono presenti più di 5.000 righe: suddividi l'esportazione in parti.")
        return first_headers, result, warnings
    except StatementError:
        raise
    except Exception as exc:
        raise StatementError("Excel illeggibile, protetto o con un formato non supportato") from exc


def _read_csv(blob):
    if b"\x00" in blob[:200] and not (blob.startswith(b"\xff\xfe") or blob.startswith(b"\xfe\xff")):
        raise StatementError("Il CSV contiene dati binari")
    content = None
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            content = blob.decode(encoding)
            break
        except UnicodeError:
            pass
    if content is None:
        raise StatementError("Codifica CSV non supportata")
    if not content.strip():
        raise StatementError("CSV vuoto")
    fallback = None
    for skip in range(40):
        try:
            frame = pd.read_csv(
                StringIO(content),
                sep=None,
                engine="python",
                skiprows=skip,
                dtype=str,
                keep_default_na=False,
                on_bad_lines="error",
            )
        except (pd.errors.ParserError, pd.errors.EmptyDataError, csv.Error, ValueError):
            continue
        if not len(frame.columns):
            continue
        headers, rows = frame_rows(frame)
        if has_required(suggested(headers)):
            return headers, rows, []
        if fallback is None and len(headers) >= 3 and rows:
            fallback = (headers, rows)
    if fallback is not None:
        return (
            fallback[0],
            fallback[1],
            ["Colonne sconosciute: scegli manualmente data, descrizione e importo."],
        )
    raise StatementError("Non è stata trovata una tabella CSV utilizzabile")


def detect_document_identity(blob: bytes, filename: str):
    """Return only non-sensitive evidence: a SHA256 of full IBAN, four tail digits,
    and issuer. The raw identifier NEVER enters the database or API response.
    """
    if not filename.casefold().endswith(".pdf") or not blob.startswith(b"%PDF-"):
        return None
    try:
        import pdfplumber

        with pdfplumber.open(BytesIO(blob)) as document:
            if not document.pages:
                return None
            text = document.pages[0].extract_text() or ""
        normalized = norm(text)
        if not ("bbva" in normalized or "bbvaitmm" in normalized or "banco bilbao vizcaya" in normalized):
            return None
        identifier = re.search(r"\bIBAN\s*:\s*([A-Za-z]{2}\d{2}[A-Za-z0-9 ]{11,38})", text, re.I)
        if not identifier:
            return None
        full = re.sub(r"\s+", "", identifier.group(1)).upper()
        if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", full):
            return None
        return {
            "issuer": "BBVA",
            "identifier_type": "iban",
            "identifier_hash": sha256(full.encode()).hexdigest(),
            "last4": full[-4:],
        }
    except Exception:
        return None


def _statement_period(text):
    match = re.search(
        r"Periodo di riferimento\s+(\d{2}/\d{2}/\d{4})\s+fino a\s+(\d{2}/\d{2}/\d{4})", text, re.I
    )
    if not match:
        return None
    begin = parse_date(match.group(1))
    end = parse_date(match.group(2))
    if end < begin:
        raise StatementError("Periodo PDF non valido: fine precedente all'inizio")
    return begin, end


def _complete_pdf_date(value, period):
    s = str(value or "").strip()
    if not re.fullmatch(r"\d{1,2}/\d{1,2}", s):
        return parse_date(s).isoformat()
    if not period:
        raise StatementError("Data PDF senza anno e periodo di riferimento assente")
    start, end = period
    results = []
    for year in range(start.year, end.year + 1):
        try:
            candidate = parse_date(s + "/" + str(year))
        except (ValueError, StatementError):
            continue
        if start <= candidate <= end:
            results.append(candidate)
    if len(results) != 1:
        raise StatementError("Data PDF senza anno non riconducibile in modo univoco al periodo: " + s)
    return results[0].isoformat()


def _read_pdf(blob):
    if not blob.startswith(b"%PDF-"):
        raise StatementError("Il contenuto non è un PDF valido")
    try:
        import pdfplumber

        results = []
        headers = None
        warnings = []
        metadata = []
        period = None
        issuer_bbva = False
        with pdfplumber.open(BytesIO(blob)) as document:
            if len(document.pages) > 60:
                raise StatementError("PDF troppo lungo: massimo 60 pagine")
            for pageno, page in enumerate(document.pages, 1):
                page_text = page.extract_text() or ""
                metadata.append(page_text)
                if pageno == 1:
                    period = _statement_period(page_text)
                    normalized = norm(page_text)
                    issuer_bbva = "estratto conto trimestrale" in normalized and (
                        "bbvaitmm" in normalized
                        or "banco bilbao vizcaya" in normalized
                        or "bbva" in normalized
                    )
                for table in page.extract_tables() or []:
                    if not table:
                        continue
                    head = clean_headers(table[0])
                    if not has_required(suggested(head)):
                        continue
                    if headers is not None and head != headers:
                        raise StatementError(
                            f"Layout di tabelle PDF differenti alla pagina {pageno}: analisi manuale necessaria."
                        )
                    headers = head
                    mapped = suggested(head)
                    for cells in table[1:]:
                        if len(cells) != len(head):
                            raise StatementError(
                                f"Riga PDF incompleta alla pagina {pageno}: nessuna importazione automatica"
                            )
                        row = dict(zip(head, [re.sub(r"\s+", " ", str(v or "")).strip() for v in cells]))
                        if not any(row.values()):
                            continue
                        if issuer_bbva:
                            row[mapped["date"]] = _complete_pdf_date(row[mapped["date"]], period)
                            if mapped.get("value_date") and row.get(mapped["value_date"]):
                                # Value date may precede statement start by several days:
                                # infer year from accounting date, without requiring period bounds.
                                original = row[mapped["value_date"]]
                                if re.fullmatch(r"\d{1,2}/\d{1,2}", original):
                                    accounting = parse_date(row[mapped["date"]])
                                    alternatives = []
                                    for year in {accounting.year - 1, accounting.year, accounting.year + 1}:
                                        try:
                                            value_date = parse_date(original + "/" + str(year))
                                            if abs((value_date - accounting).days) <= 15:
                                                alternatives.append(value_date)
                                        except StatementError:
                                            continue
                                    if len(alternatives) != 1:
                                        raise StatementError("Data valuta BBVA non univoca: " + original)
                                    row[mapped["value_date"]] = alternatives[0].isoformat()
                        results.append(row)
                        if len(results) > MAX_ROWS:
                            raise StatementError("Massimo 5.000 righe per importazione")
        if not headers or not results:
            raise StatementError(
                "Il PDF non contiene tabelle testuali affidabili. Servono CSV/XLSX oppure un parser locale verificato per questo layout."
            )
        if issuer_bbva:
            if not period:
                raise StatementError(
                    "PDF BBVA trimestrale: periodo di riferimento mancante. Non è sicuro completare le date."
                )
            mapped = suggested(headers)
            joined = "\n".join(metadata)
            matches = []
            for label, description, when in (
                ("inizio", "Saldo iniziale", period[0]),
                ("fine", "Saldo finale", period[1]),
            ):
                match = re.search(
                    r"Saldo\s+" + label + r"\s+trimestre\s*:\s*([0-9.,]+)\s*\(EUR\)", joined, re.I
                )
                if not match:
                    raise StatementError(
                        "PDF BBVA: saldo " + label + " trimestre non presente, riconciliazione impossibile"
                    )
                matches.append((description, when, match.group(1)))
            opening, closing = matches
            for description, when, amount in (opening, closing):
                row = {col: "" for col in headers}
                row[mapped["date"]] = when.isoformat()
                row[mapped["description"]] = description
                row[mapped["amount"]] = amount
                if mapped.get("currency"):
                    row[mapped["currency"]] = "EUR"
                if description == "Saldo iniziale":
                    results.insert(0, row)
                else:
                    results.append(row)
            warnings.append(
                "BBVA trimestrale riconosciuto: due saldi informativi (non transazioni), date con anno ricavato dal periodo, saldo progressivo conservato."
            )
        else:
            warnings.append("PDF testuale: controlla tutte le righe in anteprima.")
        return headers, results, warnings
    except StatementError:
        raise
    except Exception as exc:
        raise StatementError("PDF non leggibile o cifrato: nessun movimento importato") from exc


def read_document(blob: bytes, filename: str):
    """Parse a CSV, XLSX or PDF statement. Raises StatementError."""
    if len(blob) > MAX_BYTES:
        raise StatementError("Dimensione massima file: 10 MB")
    ext = Path(filename).suffix.casefold()
    if ext == ".xlsx":
        return _read_excel(blob)
    if ext == ".csv":
        return _read_csv(blob)
    if ext == ".pdf":
        return _read_pdf(blob)
    raise StatementError("Formato non supportato. Usa un file CSV, XLSX o PDF testuale")


def _minor(value):
    return parse_money(value)


def _transaction_amount(row, mapping):
    if mapping.get("amount"):
        return _minor(row.get(mapping["amount"], ""))
    credit = abs(_minor(row.get(mapping.get("credit"), "")))
    debit = abs(_minor(row.get(mapping.get("debit"), "")))
    if credit and debit:
        raise StatementError("Entrata e uscita sulla stessa riga; verifica i valori originali")
    return credit - debit


def _stable_reference(account_id, ref):
    value = str(ref).strip()
    if len(value) < 5 or norm(value) in {"0", "none", "nan"}:
        return None
    return sha256(json.dumps(["reference", account_id, value], ensure_ascii=False).encode()).hexdigest()


def _fingerprint(row, mapping, account_id, dt, amount, desc):
    reference = row.get(mapping.get("reference", ""), "")
    stable = _stable_reference(account_id, reference)
    if stable:
        return stable
    basic = fingerprint(account_id, dt, amount, desc)
    bank_balance = row.get(mapping.get("running_balance", ""), "")
    if str(bank_balance).strip() != "":
        try:
            minor_balance = _minor(bank_balance)
            return sha256(json.dumps(["bank_balance_v1", basic, minor_balance]).encode()).hexdigest()
        except StatementError:
            # The statement still works; an invalid running balance is not a
            # permission to invent data. Duplicates without reference go to review.
            pass
    return basic


def _raw_balance_minor(raw):
    """Extract a bank's *post-transaction* balance from saved raw source.
    Helps flag a transfer between CSV/PDF layouts when descriptions differ.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    if not isinstance(raw, dict):
        return None
    names = {
        "disponibile",
        "saldo",
        "saldo eur",
        "saldo progressivo",
        "saldo disponibile",
        "balance",
        "running balance",
        "balance after",
        "available balance",
    }
    for key, value in raw.items():
        if norm(key) in names and str(value or "").strip():
            try:
                return parse_money(value)
            except (StatementError, ValueError):
                return None
    return None


def build_preview(rows, mapping, account, db):
    """Turn mapped rows into preview transactions and warnings."""
    if not has_required(mapping):
        return [], ["Seleziona data, descrizione e importo oppure entrate/uscite."]
    columns = set(rows[0]) if rows else set()
    for name in mapping.values():
        if name and name not in columns:
            raise StatementError(f"Colonna assente: {name}")
    old_rows = list(db.scalars(select(Transaction).where(Transaction.account_id == account.account_id)))
    existing = set(tx.fingerprint for tx in old_rows)
    # For BBVA PDF/XLSX comparison, the same accounting date + signed amount +
    # running balance but different narrative is a possible duplicate, not a
    # proven distinct movement. It MUST go to review, never be auto-imported.
    old_positions = set()
    for tx in old_rows:
        balance = _raw_balance_minor(tx.source_details)
        if balance is not None:
            old_positions.add((tx.date, tx.amount_minor, tx.currency, balance))
    preview = []
    frequency = Counter()
    new_positions = set()
    for index, row in enumerate(rows, 1):
        if not any(str(value).strip() for value in row.values()):
            continue
        result = {"row_index": index, "raw": row, "status": "new", "issue": None}
        try:
            if mapping.get("status"):
                state = norm(row.get(mapping["status"], ""))
                if state in FAILED_STATES:
                    result.update(status="ignored", issue="Stato non contabilizzato: " + state)
                    preview.append(result)
                    continue
            date_value = parse_date(row.get(mapping["date"], ""))
            desc = re.sub(r"\s+", " ", str(row.get(mapping["description"], ""))).strip()
            if not desc:
                raise StatementError("Descrizione mancante")
            signed_minor = _transaction_amount(row, mapping)
            currency = (
                str(row.get(mapping.get("currency", ""), account.currency) or account.currency)
                .strip()
                .upper()
            )
            result.update(
                date=date_value.isoformat(), description=desc, amount_minor=signed_minor, currency=currency
            )
            balance_kind = is_balance_summary(desc)
            if balance_kind:
                result.update(
                    status="ignored",
                    issue=(
                        "Saldo "
                        + ("iniziale" if balance_kind == "opening" else "finale")
                        + " informativo: NON è una transazione"
                    ),
                )
                preview.append(result)
                continue
            if not re.fullmatch(r"[A-Z]{3}", currency) or currency != account.currency:
                raise StatementError(
                    "Valuta della riga non compatibile con il conto: " + currency + " / " + account.currency
                )
            if signed_minor == 0:
                raise StatementError("Importo zero: possibile riga riepilogativa")
            fp = _fingerprint(row, mapping, account.account_id, date_value, signed_minor, desc)
            result["fingerprint"] = fp
            frequency[fp] += 1
            if fp in existing:
                result.update(status="duplicate", issue="Operazione già presente nel conto")
            elif mapping.get("running_balance"):
                balance = _raw_balance_minor(row)
                if balance is not None:
                    match = (date_value, signed_minor, currency, balance)
                    if match in old_positions or match in new_positions:
                        result.update(
                            status="review",
                            issue="Possibile movimento già presente in un altro estratto con descrizione diversa: data/importo/saldo progressivo coincidono. Verifica prima di registrarlo.",
                        )
                    new_positions.add(match)
        except (StatementError, ValueError, KeyError, TypeError) as exc:
            result.update(status="review", issue=str(exc))
        preview.append(result)
    for item in preview:
        fp = item.get("fingerprint")
        if fp and frequency[fp] > 1 and item["status"] == "new":
            item.update(status="review", issue="Stessa identità bancaria ripetuta: verifica manualmente")
    return preview, []


def reconciliation(rows, mapping):
    """Statement-level reconciliation. Includes duplicate rows present in *this*
    statement, and never treats opening/closing balances as financial movements.
    """
    if not has_required(mapping):
        return None
    opening = []
    closing = []
    movements = 0
    unverified = 0
    currency = None
    for row in rows:
        desc = str(row.get(mapping["description"], "")).strip()
        typ = is_balance_summary(desc)
        try:
            amount = _transaction_amount(row, mapping)
        except (StatementError, ValueError):
            unverified += 1
            continue
        if typ == "opening":
            opening.append(amount)
        elif typ == "closing":
            closing.append(amount)
        else:
            if mapping.get("status") and norm(row.get(mapping["status"], "")) in FAILED_STATES:
                continue
            if amount:
                movements += amount
            else:
                unverified += 1
        currency = currency or str(row.get(mapping.get("currency", ""), "EUR") or "EUR").upper()
    if not opening and not closing and mapping.get("running_balance"):
        # Latest-transactions exports usually contain a post-transaction balance
        # on EVERY row rather than opening/closing summary rows. Preserve their
        # original row order and reconcile each consecutive step.
        entries = []
        try:
            for row in rows:
                if is_balance_summary(str(row.get(mapping["description"], ""))):
                    return None
                when = parse_date(row.get(mapping["date"], ""))
                amount = _transaction_amount(row, mapping)
                balance = _raw_balance_minor(row)
                if not amount or balance is None:
                    return None
                curr = str(row.get(mapping.get("currency", ""), "EUR") or "EUR").upper()
                entries.append((when, amount, balance, curr))
        except (StatementError, TypeError, ValueError):
            return None
        if len(entries) < 2 or len(set(e[3] for e in entries)) != 1:
            return None
        desc = entries[0][0] > entries[-1][0]
        asc = entries[0][0] < entries[-1][0]
        if not (desc or asc):
            return None
        if desc:
            mismatches = sum(
                1 for newer, older in zip(entries, entries[1:]) if newer[2] - newer[1] != older[2]
            )
            start = entries[-1][2] - entries[-1][1]
            end = entries[0][2]
        else:
            mismatches = sum(
                1 for older, newer in zip(entries, entries[1:]) if older[2] + newer[1] != newer[2]
            )
            start = entries[0][2] - entries[0][1]
            end = entries[-1][2]
        signed = sum(e[1] for e in entries)
        delta = start + signed - end
        return {
            "opening_minor": start,
            "closing_minor": end,
            "sum_movements_minor": signed,
            "difference_minor": delta,
            "currency": entries[0][3],
            "complete": True,
            "balanced": mismatches == 0 and delta == 0,
            "unverified_count": mismatches,
            "source": "running_balance",
            "checked_transitions": len(entries) - 1,
        }
    if len(opening) != 1 or len(closing) != 1:
        return None
    delta = opening[0] + movements - closing[0]
    return {
        "opening_minor": opening[0],
        "closing_minor": closing[0],
        "sum_movements_minor": movements,
        "difference_minor": delta,
        "currency": currency or "EUR",
        "complete": unverified == 0,
        "balanced": delta == 0 and unverified == 0,
        "unverified_count": unverified,
    }
