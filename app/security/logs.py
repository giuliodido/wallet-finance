"""Log redaction: amounts, account numbers, paths, bank narratives and exception messages."""

import logging
import re
import traceback
from pathlib import PurePath

_PATTERNS = (
    (
        re.compile(
            r"(?i)\b(description|descrizione|causale|note|filename|password|recovery_code)\b(\s*[=:]\s*).+"
        ),
        r"\1\2[redacted]",
    ),
    (re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b"), "[iban]"),
    (re.compile(r"(?<![\w.])\d{13,19}(?!\w)"), "[number]"),
    (re.compile(r"(?:[A-Za-z]:\\|\\\\|(?<![\w:/])/(?=[\w.-]+/))[^\s'\"]+"), "[path]"),
    (
        re.compile(
            r"(?<![\w.])[-+]?(?:[€$£]\s?)?\d{1,3}(?:[.,' ]\d{3})*[.,]\d{2}(?![\w.])(?:\s?(?:€|EUR|USD|GBP|CHF))?"
        ),
        "[amount]",
    ),
    (re.compile(r"(?i)\b(amount\w*|importo|balance\w*|saldo)\b(\s*[=:]\s*)-?\d+"), r"\1\2[amount]"),
)


def redact(text: str) -> str:
    """Mask sensitive values in a log string."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFormatter(logging.Formatter):
    """Log formatter that redacts messages and drops exception text."""
    def format(self, record: logging.LogRecord) -> str:
        """Format a record and redact the result."""
        return redact(super().format(record))

    def formatException(self, exc_info) -> str:
        # Exception messages routinely embed the offending row or file path: keep type and frames only.
        """Render exception type and frames without the message."""
        kind, _, tb = exc_info
        frames = [
            f"  {PurePath(f.filename).name}:{f.lineno} in {f.name}" for f in traceback.extract_tb(tb)[-8:]
        ]
        return "\n".join([kind.__name__, *frames])


def configure_logging() -> None:
    """Route root logging through the redacting formatter."""
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers[:] = []
        logger.propagate = name != "uvicorn.access"
    # pdfminer logs fragments of the parsed document.
    for name in ("pdfminer", "pdfplumber"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
