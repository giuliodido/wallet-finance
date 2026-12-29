"""Local and explainable transaction presentation. No network calls or AI guesses.

Original bank descriptions and fingerprints remain unchanged. This module decides
only an optional short display label and conservative category suggestion.
"""

from __future__ import annotations

import re
import unicodedata

CATEGORY_NAMES = (
    "Alimentari",
    "Ristoranti e bar",
    "Casa e affitto",
    "Bollette e utenze",
    "Telefonia e Internet",
    "Trasporti e carburante",
    "Trasporti pubblici",
    "Viaggi e alloggi",
    "Salute e farmacia",
    "Visite mediche e ospedale",
    "Cura personale e bellezza",
    "Shopping e abbigliamento",
    "Elettronica",
    "Abbonamenti e digitale",
    "Istruzione e libri",
    "Sport e tempo libero",
    "Animali domestici",
    "Assicurazioni",
    "Tasse e commissioni",
    "Stipendio e lavoro",
    "Interessi e rendimenti",
    "Rimborsi",
    "Trasferimenti",
    "Prelievi e contanti",
    "Investimenti e risparmio",
    "Regali e donazioni",
    "Bambini e famiglia",
    "Servizi professionali",
    "Altro",
    "Da classificare",
)

RULES = (
    (
        "Interessi e rendimenti",
        r"\b(?:liquidazione interessi|interessi (?:attivi|creditori|sul saldo)|interest credit|interest paid|rendimento deposito)\b",
    ),
    (
        "Stipendio e lavoro",
        r"\b(?:stipendio|retribuzione|salary|payroll|pensione (?:inps|mensile)|compenso arbitrag|rimborso spese lavoro)\b",
    ),
    ("Rimborsi", r"\b(?:rimborso(?: acquisto)?|refund|storno pagamento|restituzione importo)\b"),
    (
        "Alimentari",
        r"\b(?:supermercat[oi]|alimentari|esselunga|carrefour|conad|lidl|aldi|eurospin|pam panorama|coop supermercat|famila|ipermercat|spesa alimentare|macelleria|panetteria|fruttivendolo)\b",
    ),
    (
        "Ristoranti e bar",
        r"\b(?:ristorant[ei]|trattoria|pizzeria|pizza|sushi|gelateria|pasticceria|bar (?:[a-z]|$)|caffe|caffetteria|tavola calda|mcdonald|mc donald|burger king|kfc|just eat|deliveroo|glovo|food delivery)\b",
    ),
    (
        "Telefonia e Internet",
        r"\b(?:tim (?:mobile|telefonia|fibra)|vodafone|windtre|iliad|fastweb|ho mobile|very mobile|poste mobile|telefonia|ricarica telefonica|internet casa|fibra ottica)\b",
    ),
    (
        "Bollette e utenze",
        r"\b(?:bolletta|energia elettrica|fornitura gas|luce e gas|enel energia|eni plenitude|a2a energia|hera comm|acea|servizio idrico|acqua potabile|rifiuti urbani|tari)\b",
    ),
    (
        "Trasporti e carburante",
        r"\b(?:benzina|diesel|gasolio|distributore carburante|carburante|eni station|q8|ip (?:carburanti|stazione)|shell|autostrade per l italia|pedaggio|telepass|parcheggio|parking|garage auto)\b",
    ),
    (
        "Trasporti pubblici",
        r"\b(?:trenitalia|italo treno|atm milano|biglietto metro|metro milano|autobus|trasporto pubblico|abbonamento treno)\b",
    ),
    (
        "Viaggi e alloggi",
        r"\b(?:booking com|airbnb|ryanair|easyjet|wizz air|hotel|albergo|ostello|volo aereo|expedia|agoda)\b",
    ),
    (
        "Salute e farmacia",
        r"\b(?:farmacia|parafarmacia|medicinale|farmaco|ottica occhiali|redcare|drmax|dr max)\b",
    ),
    (
        "Visite mediche e ospedale",
        r"\b(?:ospedale|pronto soccorso|clinica|visita medica|visita specialistica|ticket sanitario|studio medico|centro medico|laboratorio analisi|dentista)\b",
    ),
    (
        "Cura personale e bellezza",
        r"\b(?:parrucchiere|barbiere|estetista|salone bellezza|cosmetici|profumeria|sephora|douglas|notino)\b",
    ),
    ("Animali domestici", r"\b(?:veterinario|clinica veterinaria|pet shop|arcaplanet|zooplus)\b"),
    (
        "Casa e affitto",
        r"\b(?:affitto|canone locazione|condominio|spese condominiali|ikea|leroy merlin|brico center|bricoman|manutenzione casa)\b",
    ),
    (
        "Elettronica",
        r"\b(?:mediaworld|unieuro|euronics|apple store|samsung store|computer|smartphone|telefono cellulare|elettrodomestici|ps5|iphone|ipad)\b",
    ),
    (
        "Shopping e abbigliamento",
        r"\b(?:zara|h m|zalando|vinted|vestiaire collective|uniqlo|ovs|primark|decathlon abbigliamento|abbigliamento|scarpe|scarperia|about you|asos|mango mng)\b",
    ),
    (
        "Abbonamenti e digitale",
        r"\b(?:netflix|spotify|youtube premium|disney plus|amazon prime|chatgpt plus|openai|google one|apple music|abbonamento streaming)\b",
    ),
    (
        "Istruzione e libri",
        r"\b(?:universita|tasse universitarie|libreria|libri scolastici|corso online|udemy|coursera)\b",
    ),
    (
        "Sport e tempo libero",
        r"\b(?:palestra|fitness|piscina|cinema|teatro|biglietto concerto|stadio|sportiva|gymbeam)\b",
    ),
    (
        "Assicurazioni",
        r"\b(?:assicurazione|polizza|unipol|generali assicurazioni|allianz|axa assicurazioni|rc auto)\b",
    ),
    (
        "Tasse e commissioni",
        r"\b(?:imposta di bollo|imposte e tasse|commissione bancaria|canone conto corrente|f24|tassa comunale|spese bancarie|commissione bonifico)\b",
    ),
    (
        "Trasferimenti",
        r"\b(?:giroconto|trasferimento tra conti|bonifico interno|trasferimento interno|spostamento fondi)\b",
    ),
    ("Prelievi e contanti", r"\b(?:prelievo atm|prelievo bancomat|ritiro contante|prelievo contanti)\b"),
    (
        "Investimenti e risparmio",
        r"\b(?:acquisto etf|vendita etf|acquisto azioni|sottoscrizione fondo|versamento pac|deposito vincolato)\b",
    ),
    ("Regali e donazioni", r"\b(?:donazione|beneficenza|regalo compleanno)\b"),
)
COMPILED = [(name, re.compile(pattern)) for name, pattern in RULES]


def normalize(value):
    """Lowercase, strip accents and collapse punctuation for matching."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.casefold())).strip()


def merchant_key(description):
    """Stable merchant/rule identity. Never extract a merchant from an arbitrary payment.
    Generic CARD/PAYPAL-only bank descriptions should not teach wrong mappings.
    """
    # Direct debit: stable creditor name follows the changing SDD mandate metadata.
    direct_debit = re.search(r"(?i)\bcreditor\s+id[.:\s]+[A-Z0-9]+\s+(.+)$", str(description or ""))
    if direct_debit:
        candidate = normalize(direct_debit.group(1))
        if len(candidate) >= 4:
            return candidate[:140]
    # For card transactions, dates and masked card numbers vary even for the same merchant.
    # Learn from a stable payee extracted from the bank's explicit "presso" field.
    merchant = (
        short_description(description)
        if re.search(r"(?i)\bpresso\s+", str(description or ""))
        else description
    )
    s = normalize(merchant)
    if not s or len(s) > 140:
        s = s[:140]
    if s in {
        "paypal",
        "pagamento paypal",
        "paypal europe",
        "operazione mastercard",
        "pagamento mastercard",
        "pagamento carta",
        "pos",
        "bonifico",
    }:
        return ""
    return s


_NOISE_TOKENS = {
    "pagamento",
    "pagamenti",
    "carta",
    "con",
    "operazione",
    "operazioni",
    "mastercard",
    "visa",
    "maestro",
    "contactless",
    "pos",
    "n",
    "num",
    "numero",
    "data",
    "ora",
    "presso",
    "esercente",
    "transazione",
    "div",
    "importo",
    "in",
    "eur",
    "euro",
    "di",
    "a",
    "il",
    "la",
    "su",
    "del",
    "della",
    "autorizzazione",
    "rif",
    "riferimento",
    "ref",
    "apple",
    "pay",
    "google",
    "xxxx",
    "card",
    "payment",
    "purchase",
    "acquisto",
    "addebito",
    "sdd",
    "sepa",
}
_GENERIC_KEYS = {"paypal", "bonifico", "pagamento", "giroconto", "commissioni", "prelievo", "bancomat", "atm"}


def similarity_key(description, provider=""):
    """Conservative key used only to find 'similar' movements: same merchant, ignoring
    dates, card numbers, references and generic payment words. Empty means 'too generic'."""
    base = short_description(description, provider) if description else ""
    text = normalize(base)
    tokens = [
        t for t in text.split() if t not in _NOISE_TOKENS and not any(ch.isdigit() for ch in t) and len(t) > 1
    ]
    key = " ".join(tokens[:6])
    if len(key) < 4 or key in _GENERIC_KEYS:
        return ""
    return key[:120]


def _distinct_tokens(key):
    return {t for t in str(key or "").split() if len(t) >= 4 and t not in _NOISE_TOKENS}


def loose_match(key_a, key_b):
    """Same merchant written differently ("amazon" vs "amazon eu sarl"): the distinctive words of
    one key are all contained in the other. Used only to *propose* extra similar movements."""
    a, b = _distinct_tokens(key_a), _distinct_tokens(key_b)
    return bool(a) and bool(b) and (a <= b or b <= a)


def suggest_category(description, existing_rules=None, kind="ordinary"):
    """Suggest a category with confidence and source."""
    if kind == "transfer":
        return {"category": "Trasferimenti", "confidence": "high", "source": "kind"}
    if kind == "investment":
        return {"category": "Investimenti e risparmio", "confidence": "high", "source": "kind"}
    if kind == "ignore":
        return {"category": "Altro", "confidence": "high", "source": "kind"}
    s = normalize(description)
    key = merchant_key(description)
    if existing_rules and key in existing_rules:
        return {"category": existing_rules[key], "confidence": "high", "source": "user"}
    if existing_rules:
        sim = similarity_key(description)
        if sim and ("sim:" + sim) in existing_rules:
            return {"category": existing_rules["sim:" + sim], "confidence": "high", "source": "user"}
    # Continue recognizing user rules saved with an older full-description key.
    legacy_key = normalize(description)[:140]
    if existing_rules and legacy_key in existing_rules:
        return {"category": existing_rules[legacy_key], "confidence": "high", "source": "user"}
    for category, pattern in COMPILED:
        if pattern.search(s):
            return {"category": category, "confidence": "high", "source": "rule"}
    # A mere bank transfer or a merchant name alone is not enough to infer shopping.
    return {"category": "Da classificare", "confidence": "unknown", "source": "none"}


def short_description(description, provider=""):
    """Derive a readable name from a bank description."""
    original = " ".join(str(description or "").split()).strip()
    s = normalize(original)
    # BBVA card exports often include a bank-specific Revolut alias or a
    # merchant number that is not useful as a user-facing transaction name.
    if provider.casefold().startswith("bbva"):
        if re.match(r"(?i)^revolut\*+", original):
            return "Revolut"
        if re.match(r"(?i)^mc\s*donald", original):
            return "McDonald's"
    if "liquidazione interessi" in s and ("accredito" in s or "saldo mensile" in s):
        return "Interessi sul saldo · " + (provider.strip() or "Banca")
    if s in {"saldo iniziale", "saldo finale", "opening balance", "closing balance"}:
        return original
    direct_debit = re.search(r"(?i)\bcreditor\s+id[.:\s]+[A-Z0-9]+\s+(.+)$", original)
    if direct_debit:
        payee = direct_debit.group(1).strip(" -:;,.")
        if len(payee) >= 4:
            return payee[:100]
    # Respect the merchant stated in the bank data, without fabricating one.
    match = re.search(
        r"(?i)\b(?:esercente\s*[:\-]|presso\s+|merchant\s*[:\-]|pagamento a favore di\s+)([\w][\w .&'’/-]{2,100})",
        original,
    )
    if match:
        merchant = match.group(1)
        merchant = re.split(
            r"(?i)\b(?:data operazione|numero carta|carta xxxx|autorizzazione|rif(?:erimento)?\s*\d)\b",
            merchant,
        )[0]
        merchant = re.split(
            r"(?i)\s*(?:-\s*transazione\s+c.less|\b(?:div\s*=|importo\s+in|numero\s+carta|autorizzazione)\b)",
            merchant,
        )[0]
        merchant = merchant.strip(" -:;,.")
        if len(merchant) >= 3 and len(merchant) < 100:
            return merchant
    # Common verbose generic words do not add information.
    cleaned = re.sub(
        r"(?i)^(?:operazione (?:mastercard|visa)|pagamento (?:con carta|mastercard|visa)|operazione pos)\s*(?:n[.°]?\s*[\d*Xx-]+)?\s*[-:/]*\s*",
        "",
        original,
    ).strip()
    return cleaned if len(cleaned) > 4 else original


def summary_types(description):
    """Return True for balance summary rows that are not transactions."""
    return normalize(description) in {
        "saldo iniziale",
        "saldo finale",
        "saldo di apertura",
        "saldo di chiusura",
        "saldo precedente",
        "opening balance",
        "closing balance",
        "initial balance",
        "final balance",
        "saldo inizio trimestre",
        "saldo fine trimestre",
        "saldo inizio periodo",
        "saldo fine periodo",
        "saldo iniziale del periodo",
        "saldo finale del periodo",
    }
