"""Merchant identification from a bank statement line. stdlib only, no API keys.
Order: local alias table -> DuckDuckGo lite -> Wikipedia. Everything degrades gracefully offline."""

import html
import json
import re
import urllib.parse
import urllib.request

UA = "WalletPersonalApp/1.0 (private personal finance; merchant lookup)"
TIMEOUT = 5

ALIASES = [  # (regex, clean name, category)
    (r"\bamzn|amazon", "Amazon", "Shopping e abbigliamento"),
    (r"\bnetflix", "Netflix", "Abbonamenti e digitale"),
    (r"\bspotify", "Spotify", "Abbonamenti e digitale"),
    (r"\bapple\.com|\bitunes|apple services", "Apple", "Abbonamenti e digitale"),
    (r"\bgoogle\b|google \*", "Google", "Abbonamenti e digitale"),
    (r"\bdisney", "Disney+", "Abbonamenti e digitale"),
    (r"\buber\b", "Uber", "Trasporti pubblici"),
    (r"\bbooking\.com|booking com", "Booking.com", "Viaggi e alloggi"),
    (r"\bairbnb", "Airbnb", "Viaggi e alloggi"),
    (r"\bryanair|easyjet|wizz", "Voli low cost", "Viaggi e alloggi"),
    (r"\bzalando", "Zalando", "Shopping e abbigliamento"),
    (r"\bebay", "eBay", "Shopping e abbigliamento"),
    (r"\bsteam|playstation|nintendo|xbox", "Videogiochi", "Sport e tempo libero"),
    (r"\bdeliveroo|just ?eat|glovo", "Consegna cibo", "Ristoranti e bar"),
]
KEYWORD_CATEGORIES = [
    (r"supermarket|supermercato|grocery|alimentar|market\b", "Alimentari"),
    (
        r"restaurant|ristorante|pizzeria|trattoria|pub\b|\bbar\b|cafe|caffè|fast food|bakery|gelater",
        "Ristoranti e bar",
    ),
    (r"pharmacy|farmacia|parafarmacia", "Salute e farmacia"),
    (r"fuel|petrol|gas station|distributore|carburant", "Trasporti e carburante"),
    (r"hotel|hostel|resort|bed and breakfast|alloggi", "Viaggi e alloggi"),
    (r"clothing|abbigliamento|fashion|shoe|boutique|department store", "Shopping e abbigliamento"),
    (r"electronics|elettronic|computer|smartphone", "Elettronica"),
    (r"streaming|subscription|software|app store|video game", "Abbonamenti e digitale"),
    (r"gym|fitness|sport|cinema|theatre|teatro|museum", "Sport e tempo libero"),
    (r"hairdress|parrucch|beauty|barber|cosmetic|spa\b", "Cura personale e bellezza"),
    (r"insurance|assicuraz", "Assicurazioni"),
    (r"veterinar|pet shop|animali", "Animali domestici"),
    (r"book|libreria|school|universit|corsi", "Istruzione e libri"),
    (r"telecom|mobile operator|internet provider|telefonia", "Telefonia e Internet"),
    (r"electric|energia|utility|water supply|bollett", "Bollette e utenze"),
    (r"doctor|clinic|hospital|ospedale|dentist|medical", "Visite mediche e ospedale"),
]
OSM_CATEGORY = {
    "supermarket": "Alimentari",
    "convenience": "Alimentari",
    "bakery": "Alimentari",
    "restaurant": "Ristoranti e bar",
    "cafe": "Ristoranti e bar",
    "bar": "Ristoranti e bar",
    "fast_food": "Ristoranti e bar",
    "pub": "Ristoranti e bar",
    "pharmacy": "Salute e farmacia",
    "fuel": "Trasporti e carburante",
    "hotel": "Viaggi e alloggi",
    "clothes": "Shopping e abbigliamento",
    "shoes": "Shopping e abbigliamento",
    "electronics": "Elettronica",
    "hairdresser": "Cura personale e bellezza",
    "cinema": "Sport e tempo libero",
    "gym": "Sport e tempo libero",
    "fitness_centre": "Sport e tempo libero",
    "doctors": "Visite mediche e ospedale",
    "dentist": "Visite mediche e ospedale",
    "veterinary": "Animali domestici",
}

_NOISE = re.compile(
    r"\b(pagamento|pag\.?|acquisto|carta|card|pos|visa|mastercard|maestro|debit|credit|nfc|apple pay|google pay|"
    r"addebito|operazione|transazione|data|valuta|ora|n\.?|num|numero|rif|ref|cod|codice|iban|eur|sepa|sdd|"
    r"del|il|di|su|con|presso|italia|it|spa|srl|s\.r\.l|sarl|ltd|gmbh|paypal|american express|amex)\b",
    re.I,
)


def clean_query(description):
    """Strip dates, times and codes from a description before lookup."""
    t = str(description or "")
    t = re.sub(r"\d{1,2}[/.-]\d{1,2}([/.-]\d{2,4})?", " ", t)
    t = re.sub(r"\d{1,2}:\d{2}", " ", t)
    t = re.sub(r"[*#_/\\|:;,()\[\]]+", " ", t)
    t = re.sub(r"\b[\w-]*\d[\w-]*\b", " ", t)  # tokens with digits (card codes, refs)
    t = _NOISE.sub(" ", t)
    t = re.sub(r"[^\w\s&'.+-]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()[:80]


LOOKUP_HOSTS = {"lite.duckduckgo.com", "it.wikipedia.org", "nominatim.openstreetmap.org"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def fetch_text(url, timeout=TIMEOUT):
    """Fetch a lookup page with a bounded response size."""
    # SSRF guard: fixed HTTPS hosts, redirects refused.
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in LOOKUP_HOSTS:
        raise OSError("lookup destination not allowed")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "it,en;q=0.7"})
    with _OPENER.open(req, timeout=timeout) as r:
        return r.read(400_000).decode("utf-8", "replace")


def offline(url, timeout=TIMEOUT):
    """Fetcher used when web lookup is disabled. Raises OSError."""
    raise OSError("web lookup disabled")


def _category_from_text(text):
    low = (text or "").casefold()
    for rx, cat in KEYWORD_CATEGORIES:
        if re.search(rx, low):
            return cat
    return None


def _title_case(q):
    return " ".join(w.capitalize() if w.islower() or w.isupper() else w for w in q.split())[:60]


def _ddg(q, fetch):
    page = fetch("https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": q}))
    titles = [
        html.unescape(re.sub(r"<[^>]+>", "", m)).strip()
        for m in re.findall(r"class=['\"]result-link['\"][^>]*>(.*?)</a>", page, re.S)
    ][:5]
    snippets = [
        html.unescape(re.sub(r"<[^>]+>", "", m)).strip()
        for m in re.findall(r"class=['\"]result-snippet['\"][^>]*>(.*?)</td>", page, re.S)
    ][:5]
    return titles, snippets


def _wikipedia(q, fetch):
    url = "https://it.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "opensearch", "search": q, "limit": 3, "format": "json"}
    )
    data = json.loads(fetch(url))
    return data[1], data[2]


def _nominatim(q, fetch):
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": q, "format": "json", "limit": 1, "addressdetails": 0, "namedetails": 1}
    )
    data = json.loads(fetch(url))
    return data[0] if data else None


def identify_merchant(description, categories, fetch=None):
    """Returns {name, category, confidence(0-1), source, reason, query, online}. Never raises."""
    fetch = fetch or fetch_text
    raw_low = str(description or "").casefold()
    query = clean_query(description)
    valid = set(categories)
    for rx, name, cat in ALIASES:
        if re.search(rx, raw_low):
            return {
                "name": name,
                "category": cat if cat in valid else None,
                "confidence": 0.85,
                "source": "Archivio locale",
                "reason": f"Riconosciuto come {name}",
                "query": query,
                "online": False,
            }
    result = {
        "name": _title_case(query) if query else "",
        "category": None,
        "confidence": 0.0,
        "source": None,
        "reason": "Nessun riscontro online",
        "query": query,
        "online": True,
    }
    if len(query) < 3:
        result["reason"] = "Causale troppo generica per una ricerca"
        return result
    errors = 0
    try:  # OpenStreetMap: shops/venues carry a precise type
        hit = _nominatim(query, fetch)
        if hit:
            cat = OSM_CATEGORY.get(hit.get("type")) or OSM_CATEGORY.get(hit.get("addresstype"))
            nm = ((hit.get("namedetails") or {}).get("name") or hit.get("name") or "").strip()
            if cat and nm:
                result.update(
                    name=nm[:60],
                    category=cat if cat in valid else None,
                    confidence=0.7,
                    source="OpenStreetMap",
                    reason=f"Attività «{nm}» di tipo {hit.get('type')}",
                )
                return result
    except Exception:
        errors += 1
    try:
        titles, snippets = _ddg(query, fetch)
        blob = " ".join(titles + snippets)
        cat = _category_from_text(blob)
        if titles:
            result.update(
                source="DuckDuckGo",
                confidence=0.55 if cat else 0.3,
                category=cat if cat in valid else None,
                reason="Primo risultato: " + titles[0][:90],
            )
            return result
    except Exception:
        errors += 1
    try:
        titles, snippets = _wikipedia(query, fetch)
        if titles:
            cat = _category_from_text(" ".join(snippets))
            result.update(
                name=_title_case(titles[0]) if len(titles[0]) <= 40 else result["name"],
                source="Wikipedia",
                confidence=0.5 if cat else 0.3,
                category=cat if cat in valid else None,
                reason="Voce: " + titles[0][:90],
            )
            return result
    except Exception:
        errors += 1
    if errors >= 3:
        result.update(online=False, reason="Ricerca online non raggiungibile: nome ripulito dalla causale")
    return result
