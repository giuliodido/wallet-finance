"""Strict money, date and fingerprint primitives. Ambiguous input fails closed."""

import json
import re
import unicodedata
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from hashlib import sha256


class StatementError(ValueError):
    """Statement content that cannot be parsed safely."""
    pass


def normalize(value: str) -> str:
    """Lowercase, strip accents and collapse whitespace."""
    value = unicodedata.normalize("NFKD", str(value))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", value).strip().casefold()


def parse_money(value) -> int:
    """Convert an Italian or English formatted amount to minor units."""
    s = str(value).strip().replace("\u00a0", "").replace(" ", "")
    if not s or s.casefold() in {"nan", "none", "-"}:
        return 0
    negative = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[€$£]", "", s).replace("'", "")
    s = s.strip("()")
    if "," in s and "." in s:
        decimal = "," if s.rfind(",") > s.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        s = s.replace(thousands, "").replace(decimal, ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        amount = Decimal(s)
    except InvalidOperation as exc:
        raise StatementError(f"Invalid monetary amount: {value!r}") from exc
    if not amount.is_finite() or amount.as_tuple().exponent < -2:
        raise StatementError(f"Amount has unsupported precision: {value!r}")
    minor = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return -minor if negative else minor


def parse_date(value) -> date:
    """Parse the supported date formats. Raises StatementError."""
    if isinstance(value, (datetime, date)):
        return value.date() if isinstance(value, datetime) else value
    s = str(value).strip()
    if not s:
        raise StatementError("Empty transaction date")
    for fmt in (
        "%d/%m/%Y",
        "%d/%m/%y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
    ):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError as exc:
        raise StatementError(f"Unsupported or ambiguous date: {value!r}") from exc


def fingerprint(account_id: str, when: date, amount_minor: int, description: str) -> str:
    # Strict 4-field key requested: account, date, signed amount, normalized description.
    """Return the idempotency hash of a transaction."""
    raw = json.dumps(
        [account_id, when.isoformat(), amount_minor, normalize(description)],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return sha256(raw.encode("utf-8")).hexdigest()
