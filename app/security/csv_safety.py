"""CSV/formula injection neutralisation (OWASP) and card number masking.

Imported text is attacker-influenced: anyone who can send a bank transfer chooses
part of the narrative. Cells that a spreadsheet would evaluate are prefixed with an
apostrophe before they are stored.
"""

import re

TRIGGERS = ("=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20")
# Signed amounts such as "-12,50" or "+1.200,00 EUR" are data, not formulas.
_NUMERIC = re.compile(
    r"^\(?[+-]?\s*(?:[€$£]|EUR|USD|GBP|CHF)?\s*[+-]?\d[\d.,' \u00a0]*\s*(?:[€$£]|EUR|USD|GBP|CHF)?\)?$"
)
_PAN = re.compile(r"(?<![\w])(?:\d[ -]?){12,18}\d(?![\w])")


def neutralize_cell(value):
    """Prefix formula-like text so spreadsheets do not evaluate it."""
    if not isinstance(value, str):
        return value
    probe = value.lstrip(" ")
    if not probe.startswith(TRIGGERS) or probe == "-" or _NUMERIC.match(probe):
        return value
    return "'" + value


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char) * (2 if index % 2 else 1)
        total += number - 9 if number > 9 else number
    return total % 10 == 0


def mask_card_numbers(value: str) -> str:
    """Mask card numbers, keeping the last four digits."""
    def replace(match):
        digits = re.sub(r"\D", "", match.group())
        return f"Carta •••• {digits[-4:]}" if _luhn(digits) else match.group()

    return _PAN.sub(replace, value)


def neutralize_rows(headers: list[str], rows: list[dict]) -> tuple[list[str], list[dict]]:
    """Neutralise headers and cells of parsed statement rows."""
    safe_headers = [neutralize_cell(h) for h in headers]
    safe_rows = [
        {neutralize_cell(k): neutralize_cell(mask_card_numbers(v)) for k, v in row.items()} for row in rows
    ]
    return safe_headers, safe_rows
