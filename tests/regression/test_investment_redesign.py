from app.services.categories import CATEGORY_NAMES, short_description, suggest_category


def test_new_categories_are_available():
    assert "Cura personale e bellezza" in CATEGORY_NAMES
    assert "Visite mediche e ospedale" in CATEGORY_NAMES
    assert "Animali domestici" in CATEGORY_NAMES


def test_card_description_keeps_merchant_but_not_trailing_bank_noise():
    raw = ("Operazione Mastercard del 10/10/2026 alle ore 12:28 con Carta "
           "xxxxxxxxxxxx1833 Div=EUR Importo in divisa=20 / Importo in Euro=20 "
           "presso A.D.C. ASSISTENZA DEN. - Transazione C-less.")
    cleaned = short_description(raw)
    assert "A.D.C." in cleaned
    assert "Transazione C-less" not in cleaned
    assert "xxxxxxxxxxxx1833" not in cleaned


def test_personal_care_category():
    assert suggest_category("PARRUCCHIERE", {})["category"] == "Cura personale e bellezza"


def test_merchant_rule_survives_different_card_dates():
    from app.services.categories import merchant_key
    first = "Operazione Mastercard del 10/10/2026 con Carta xxxxx1833 presso A.D.C. ASSISTENZA DEN. - Transazione C-less."
    second = "Operazione Mastercard del 11/10/2026 con Carta xxxxx9999 presso A.D.C. ASSISTENZA DEN. - Transazione C-less."
    assert merchant_key(first) == merchant_key(second)
    assert merchant_key(first) != ""
