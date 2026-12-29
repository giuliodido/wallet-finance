"""Statement upload validation (OWASP File Upload): allowlist, size, content sniffing.

Nothing is written under the web root and the original bytes are discarded after parsing.
"""

import re
import zipfile
from io import BytesIO
from pathlib import PurePosixPath

from fastapi import HTTPException, UploadFile
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import PDFStream
from pdfminer.psparser import PSLiteral

MAX_BYTES = 10 * 1024 * 1024
MAX_ZIP_ENTRIES = 1000
MAX_ZIP_UNCOMPRESSED = 40 * 1024 * 1024
MAX_PDF_OBJECTS = 50_000
MAX_PDF_PAGES = 200

# The declared type is client controlled: it only filters mistakes, the content checks decide.
CONTENT_TYPES = {
    ".csv": {
        "text/csv",
        "text/plain",
        "application/csv",
        "application/vnd.ms-excel",
        "application/octet-stream",
    },
    ".xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/octet-stream",
    },
    ".pdf": {"application/pdf", "application/octet-stream"},
}
BINARY_SIGNATURES = (
    b"MZ",
    b"PK\x03\x04",
    b"%PDF-",
    b"\x7fELF",
    b"\xd0\xcf\x11\xe0",
    b"\x1f\x8b",
    b"\x89PNG",
    b"\xff\xd8\xff",
    b"GIF8",
    b"Rar!",
)
PDF_FORBIDDEN_KEYS = {"JS", "JavaScript", "EmbeddedFiles", "XFA", "RichMedia"}
PDF_FORBIDDEN_ACTIONS = {"JavaScript", "Launch", "SubmitForm", "ImportData", "GoToE", "GoToR", "Rendition"}


class UploadRejected(ValueError):
    """Uploaded content failed a safety check."""
    pass


def safe_filename(name: str) -> str:
    """Reduce a client file name to a safe base name."""
    base = PurePosixPath((name or "").replace("\\", "/")).name
    base = re.sub(r"[^\w .()\-]+", "_", base).strip(" .")
    stem, dot, extension = base.rpartition(".")
    if not dot or not stem:
        return ""
    return f"{stem.lstrip('-+@=') or 'file'}.{extension}"[-200:]


def check_csv(blob: bytes) -> None:
    """Reject binary content sent as CSV. Raises UploadRejected."""
    if blob.startswith(BINARY_SIGNATURES):
        raise UploadRejected("Il contenuto non corrisponde a un CSV")
    utf16 = blob.startswith((b"\xff\xfe", b"\xfe\xff"))
    if not utf16 and re.search(rb"[\x00-\x08\x0b\x0c\x0e-\x1a]", blob):
        raise UploadRejected("Il CSV contiene dati binari")


def check_xlsx(blob: bytes) -> None:
    """Reject non-XLSX, ZIP bombs, macros and XML entities. Raises UploadRejected."""
    if not blob.startswith(b"PK\x03\x04"):
        raise UploadRejected("Il contenuto non corrisponde a un file XLSX")
    try:
        with zipfile.ZipFile(BytesIO(blob)) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, NotImplementedError) as exc:
        raise UploadRejected("Archivio XLSX danneggiato") from exc
    names = {e.filename for e in entries}
    if not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
        raise UploadRejected("Il contenuto non corrisponde a un file XLSX")
    # Declared sizes are enforced by zipfile on read, so they bound the real expansion.
    if len(entries) > MAX_ZIP_ENTRIES or sum(e.file_size for e in entries) > MAX_ZIP_UNCOMPRESSED:
        raise UploadRejected("Archivio XLSX troppo grande una volta espanso")
    for entry in entries:
        lowered = entry.filename.lower()
        if entry.flag_bits & 0x1:
            raise UploadRejected("XLSX cifrato non supportato")
        if "vbaproject" in lowered or "/embeddings/" in lowered or "/activex/" in lowered:
            raise UploadRejected("XLSX con macro o oggetti incorporati non consentito")


def _inspect_pdf_object(value, depth=0) -> None:
    if depth > 20:
        raise UploadRejected("Struttura PDF troppo annidata")
    if isinstance(value, PDFStream):
        value = value.attrs
    if isinstance(value, dict):
        action = value.get("S")
        if PDF_FORBIDDEN_KEYS & set(value) or (
            isinstance(action, PSLiteral) and action.name in PDF_FORBIDDEN_ACTIONS
        ):
            raise UploadRejected("PDF con contenuti attivi o allegati non consentito")
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            _inspect_pdf_object(item, depth + 1)


def check_pdf(blob: bytes) -> None:
    """Walks parsed objects (including compressed object streams), not the raw bytes."""
    if not blob.startswith(b"%PDF-"):
        raise UploadRejected("Il contenuto non corrisponde a un PDF")
    try:
        document = PDFDocument(PDFParser(BytesIO(blob)))
        object_ids = {objid for xref in document.xrefs for objid in xref.get_objids()}
        if len(object_ids) > MAX_PDF_OBJECTS:
            raise UploadRejected("PDF con troppi oggetti")
        _inspect_pdf_object(document.catalog)
        # Text extraction cost grows per page and runs in the web process.
        for number, _ in enumerate(PDFPage.create_pages(document), 1):
            if number > MAX_PDF_PAGES:
                raise UploadRejected("PDF con troppe pagine")
        for objid in object_ids:
            if objid:
                _inspect_pdf_object(document.getobj(objid))
    except UploadRejected:
        raise
    except Exception as exc:
        raise UploadRejected("PDF non leggibile, cifrato o danneggiato") from exc


CHECKS = {".csv": check_csv, ".xlsx": check_xlsx, ".pdf": check_pdf}


async def read_upload(file: UploadFile) -> tuple[bytes, str]:
    """Read and validate an upload, returning bytes and safe name. Raises HTTPException."""
    filename = safe_filename(file.filename)
    extension = PurePosixPath(filename).suffix.lower()
    if extension not in CHECKS:
        raise HTTPException(415, "Sono consentiti CSV, XLSX e PDF testuali")
    if file.content_type and file.content_type.split(";")[0].strip().lower() not in CONTENT_TYPES[extension]:
        raise HTTPException(415, "Tipo di contenuto non coerente con l'estensione")
    blob = await file.read(MAX_BYTES + 1)
    await file.close()
    if len(blob) > MAX_BYTES:
        raise HTTPException(413, "Il file supera 10 MB")
    if not blob:
        raise HTTPException(422, "File vuoto")
    try:
        CHECKS[extension](blob)
    except UploadRejected as exc:
        raise HTTPException(415, str(exc)) from exc
    return blob, filename
