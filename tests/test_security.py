"""Attack-oriented tests: each one exercises a control listed in SECURITY_AUDIT.md."""

import io
import logging
import zipfile

import pytest
from fastapi.testclient import TestClient
from helpers import PASSWORD, reset_db
from openpyxl import Workbook
from sqlalchemy import func, select

from app.db.database import SessionLocal, Transaction
from app.db.models import AuthSession
from app.main import app
from app.security import uploads
from app.security.csv_safety import mask_card_numbers, neutralize_cell
from app.security.logs import RedactingFormatter

PUBLIC_ROUTES = {
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/recover"),
    ("GET", "/api/auth/questions"),
    ("POST", "/api/auth/recover-questions"),
}


@pytest.fixture()
def anonymous():
    reset_db()
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def client(anonymous):
    response = anonymous.post("/api/auth/login", json={"password": PASSWORD})
    anonymous.headers["X-Wallet-CSRF"] = response.json()["csrf"]
    return anonymous


def make_account(client, provider="Banca Demo"):
    body = {"name": provider, "provider": provider, "opening_balance_minor": 0}
    return client.post("/api/accounts", json=body).json()["account_id"]


def upload(client, account, name, content, content_type="application/octet-stream"):
    return client.post(
        "/api/imports/preview", data={"account_id": account}, files={"file": (name, content, content_type)}
    )


def api_routes():
    # Read from the router modules: FastAPI versions differ in how app.routes exposes included routers.
    from app.routes import (
        accounts,
        analytics,
        assets,
        auth,
        backup,
        imports,
        investments,
        people,
        reconciliation,
        transactions,
    )

    modules = (
        accounts,
        analytics,
        assets,
        auth,
        backup,
        imports,
        investments,
        people,
        reconciliation,
        transactions,
    )
    return [(method, route.path) for m in modules for route in m.router.routes for method in route.methods]


# --- authentication ----------------------------------------------------------


def test_every_private_route_rejects_anonymous_requests(anonymous):
    routes = [r for r in api_routes() if r not in PUBLIC_ROUTES]
    assert len(routes) > 60
    for method, path in routes:
        url = path.replace("{id}", "1").replace("{account_id}", "x").replace("{batch_id}", "1")
        response = anonymous.request(method, url, json={})
        # 422 is acceptable only if nothing ran; it must never be a success.
        assert response.status_code in {401, 422}, (method, path, response.status_code)
        if response.status_code == 422:
            assert method in {"POST", "PUT", "PATCH", "DELETE"}


@pytest.mark.parametrize("cookie", ["", "forged-token", "a" * 43])
def test_forged_session_cookie_is_rejected(anonymous, cookie):
    anonymous.cookies.set("wallet_session", cookie)
    assert anonymous.get("/api/accounts").status_code == 401


def test_session_cookie_flags_and_only_hash_is_stored(anonymous):
    response = anonymous.post("/api/auth/login", json={"password": PASSWORD})
    header = response.headers["set-cookie"].lower()
    assert "httponly" in header and "samesite=strict" in header
    with SessionLocal() as db:
        assert db.scalar(select(AuthSession.token_hash)) != response.cookies["wallet_session"]


def test_logout_revokes_the_token_server_side(client):
    token = client.cookies["wallet_session"]
    assert client.post("/api/auth/logout").status_code == 200
    client.cookies.set("wallet_session", token)
    assert client.get("/api/accounts").status_code == 401


def test_login_is_rate_limited(anonymous):
    codes = [
        anonymous.post("/api/auth/login", json={"password": "wrong-password-x"}).status_code for _ in range(8)
    ]
    assert codes[:6] == [401] * 6 and codes[6:] == [429] * 2
    assert anonymous.post("/api/auth/login", json={"password": PASSWORD}).status_code == 429


def test_validation_errors_do_not_echo_secrets(anonymous):
    response = anonymous.post("/api/auth/login", json={"password": "S3cretValue" * 40})
    assert response.status_code == 422 and "S3cretValue" not in response.text


def test_security_questions_are_disabled_by_default(anonymous):
    body = {"answer_one": "a", "answer_two": "b", "new_password": "another-long-password"}
    assert anonymous.post("/api/auth/recover-questions", json=body).status_code == 403


def test_backup_requires_password_and_contains_no_sessions(client, tmp_path):
    assert client.get("/api/backup").status_code == 405
    assert client.post("/api/backup", json={"current_password": "wrong-password-x"}).status_code == 403
    response = client.post("/api/backup", json={"current_password": PASSWORD})
    assert response.content.startswith(b"SQLite format 3")
    import sqlite3

    target = tmp_path / "copy.sqlite3"
    target.write_bytes(response.content)
    connection = sqlite3.connect(target)
    assert connection.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0] == 0
    connection.close()


# --- CSRF, Host, headers -----------------------------------------------------


def test_state_change_without_csrf_token_is_rejected(client):
    del client.headers["X-Wallet-CSRF"]
    assert client.post("/api/people", json={"name": "x"}).status_code == 403
    assert (
        client.post("/api/people", json={"name": "x"}, headers={"X-Wallet-CSRF": "wrong"}).status_code == 403
    )


@pytest.mark.parametrize(
    "headers", [{"origin": "https://evil.example"}, {"sec-fetch-site": "cross-site"}, {"origin": "null"}]
)
def test_cross_site_requests_are_rejected_including_login(anonymous, headers):
    response = anonymous.post("/api/auth/login", json={"password": PASSWORD}, headers=headers)
    assert response.status_code == 403


def test_unknown_host_header_is_rejected(anonymous):
    assert anonymous.get("/", headers={"host": "rebind.attacker.example"}).status_code == 400


def test_security_headers_present_even_on_errors(anonymous):
    for response in (anonymous.get("/"), anonymous.get("/api/accounts"), anonymous.get("/nope")):
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "script-src 'self'" in response.headers["content-security-policy"]


def test_interactive_api_docs_are_not_exposed(anonymous):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert anonymous.get(path).status_code == 404


# --- SQL injection -----------------------------------------------------------

INJECTIONS = [
    "' OR '1'='1",
    "'; DROP TABLE transactions; --",
    "1 UNION SELECT password_hash FROM wallet_credentials",
    "%' OR 1=1 --",
]


@pytest.mark.parametrize("payload", INJECTIONS)
def test_sql_injection_in_search_filters_is_inert(client, payload):
    account = make_account(client)
    row = {"account_id": account, "date": "2025-01-01", "amount_minor": -100, "description": "Spesa demo"}
    client.post("/api/transactions", json=row)
    for name in ("q", "category", "account_id"):
        response = client.get("/api/transactions", params={name: payload})
        assert response.status_code == 200 and response.json()["total"] == 0, name
    assert client.get("/api/transactions", params={"kind": payload}).status_code == 422
    assert client.get("/api/dashboard", params={"account_ids": payload, "kinds": payload}).status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Transaction)) == 1


# --- uploads -----------------------------------------------------------------


def zipped(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def workbook_bytes():
    buffer = io.BytesIO()
    book = Workbook()
    book.active.append(["Data", "Descrizione", "Importo"])
    book.save(buffer)
    return buffer.getvalue()


def minimal_pdf(catalog_extra=b""):
    """Hand-built PDF with a valid xref table."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R " + catalog_extra + b">>",
        b"<< /Type /Pages /Kids [] /Count 0 >>",
        b"<< /S /JavaScript /JS (app.alert\\(1\\)) >>",
    ]
    if not catalog_extra:
        objects = objects[:2]
    out, offsets = bytearray(b"%PDF-1.7\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start)
    return bytes(out)


@pytest.mark.parametrize(
    "name,content",
    [
        ("malware.csv", b"MZ\x90\x00\x03\x00\x00\x00"),
        ("archive.csv", b"PK\x03\x04junk"),
        ("binary.csv", b"Data;Descrizione\x00\x01"),
        ("fake.pdf", b"<html><script>alert(1)</script></html>"),
        ("broken.pdf", b"%PDF-1.7 not really"),
        ("fake.xlsx", b"Data;Descrizione;Importo\n"),
        ("zip.xlsx", zipped({"hello.txt": "x"})),
        (
            "macro.xlsx",
            zipped({"[Content_Types].xml": "<x/>", "xl/workbook.xml": "<x/>", "xl/vbaProject.bin": "x"}),
        ),
        ("shell.exe", b"MZ"),
        ("page.html", b"<html>"),
        ("double.pdf.php", b"<?php"),
    ],
)
def test_disguised_or_invalid_uploads_are_rejected(client, name, content):
    account = make_account(client)
    assert upload(client, account, name, content).status_code == 415
    assert client.get("/api/imports").json() == []


def test_declared_content_type_must_match_extension(client):
    account = make_account(client)
    assert upload(client, account, "a.csv", b"Data;Descrizione;Importo\n", "text/html").status_code == 415


def test_zip_bomb_is_rejected(client, monkeypatch):
    monkeypatch.setattr(uploads, "MAX_ZIP_UNCOMPRESSED", 1_000_000)
    bomb = zipped({"[Content_Types].xml": "<x/>", "xl/workbook.xml": b"0" * 2_000_000})
    assert upload(client, make_account(client), "bomb.xlsx", bomb).status_code == 415


def test_legitimate_workbook_passes_the_checks():
    uploads.check_xlsx(workbook_bytes())


def test_pdf_with_active_content_is_rejected():
    uploads.check_pdf(minimal_pdf())
    with pytest.raises(uploads.UploadRejected, match="contenuti attivi"):
        uploads.check_pdf(minimal_pdf(b"/OpenAction 3 0 R "))


def test_pdf_object_walk_flags_forbidden_keys():
    with pytest.raises(uploads.UploadRejected):
        uploads._inspect_pdf_object({"Names": {"EmbeddedFiles": {}}})


@pytest.mark.parametrize("size", [uploads.MAX_BYTES + 1, 12 * 1024 * 1024])
def test_oversized_upload_is_rejected(client, size):
    assert upload(client, make_account(client), "big.csv", b"a" * size).status_code == 413


def test_chunked_oversized_body_without_content_length_is_rejected(client):
    def chunks():
        for _ in range(13):
            yield b"a" * (1024 * 1024)

    response = client.post("/api/people", content=chunks(), headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_path_traversal_filename_is_reduced_to_basename(client):
    response = upload(
        client, make_account(client), "../../etc/x.csv", b"Data;Descrizione;Importo\n01/01/2025;a;-1\n"
    )
    assert response.json()["filename"] == "x.csv"


# --- formula injection and data minimisation -----------------------------------

PAYLOADS = ['=HYPERLINK("http://evil.example","x")', "+cmd|' /C calc'!A0", "-2+3+cmd", "@SUM(1+1)", "\t=1+1"]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_formula_payloads_are_neutralised(payload):
    assert neutralize_cell(payload) == "'" + payload


@pytest.mark.parametrize(
    "value", ["-12,50", "+1.200,00", "- 45.00 EUR", "(12,00)", "-€ 3", "-", "Spesa - demo", ""]
)
def test_amounts_and_plain_text_are_left_untouched(value):
    assert neutralize_cell(value) == value


def test_formula_injection_is_neutralised_on_import_and_manual_entry(client):
    account = make_account(client)
    csv_data = 'Data;Descrizione;Importo\n01/01/2025;"=1+1";-10,00\n02/01/2025;@SUM(A1);-5,00\n'
    batch = upload(client, account, "evil.csv", csv_data.encode()).json()
    assert [r["description"] for r in batch["rows"]] == ["'=1+1", "'@SUM(A1)"]
    assert [r["amount_minor"] for r in batch["rows"]] == [-1000, -500]
    manual = {
        "account_id": account,
        "date": "2025-01-03",
        "amount_minor": -1,
        "description": "=2+2",
        "note": "+x",
    }
    created = client.post("/api/transactions", json=manual).json()
    assert created["description"] == "'=2+2" and created["note"] == "'+x"


def test_card_numbers_are_masked():
    assert mask_card_numbers("POS 4111 1111 1111 1111 demo") == "POS Carta •••• 1111 demo"
    assert mask_card_numbers("rif 1234567890123") == "rif 1234567890123"


def test_log_formatter_redacts_financial_data():
    formatter = RedactingFormatter("%(message)s")
    try:
        raise ValueError("row: Bonifico a Mario Rossi 1.234,56")
    except ValueError:
        import sys

        record = logging.LogRecord(
            "x",
            logging.ERROR,
            __file__,
            1,
            "file C:\\Users\\someone\\estratto.csv saldo 1.234,56 EUR iban IT60X0542811101000000123456 description=Affitto",
            None,
            sys.exc_info(),
        )
    output = formatter.format(record)
    for secret in ("Mario", "1.234,56", "IT60X", "someone", "Affitto"):
        assert secret not in output
    assert "ValueError" in output


def test_oversized_integers_are_refused(client):
    body = {
        "account_id": make_account(client),
        "date": "2025-01-01",
        "amount_minor": 10**30,
        "description": "x",
    }
    assert client.post("/api/transactions", json=body).status_code == 422


def test_merchant_lookup_makes_no_network_call_by_default(client, monkeypatch):
    from app.services import merchant_lookup

    def explode(*_, **__):
        raise AssertionError("outbound request")

    monkeypatch.setattr(merchant_lookup._OPENER, "open", explode)
    row = {
        "account_id": make_account(client),
        "date": "2025-01-01",
        "amount_minor": -1,
        "description": "POS Negozio Ignoto",
    }
    created = client.post("/api/transactions", json=row).json()
    result = client.post(f"/api/transactions/{created['id']}/identify-web")
    assert result.status_code == 200 and result.json()["online"] is False
