"""Second round of attack-driven tests, one per finding in PENTEST_REPORT.md."""

import urllib.request

import pytest
from fastapi.testclient import TestClient
from helpers import PASSWORD, reset_db
from reportlab.pdfgen import canvas

from app.main import app
from app.security import ratelimit, uploads
from app.security.csv_safety import neutralize_cell
from app.services import merchant_lookup


@pytest.fixture()
def anonymous():
    reset_db()
    with TestClient(app) as c:
        yield c


def login(client, **headers):
    return client.post("/api/auth/login", json={"password": PASSWORD}, headers=headers)


@pytest.mark.parametrize(
    "host", ["evil.test@testserver", "testserver/..", "[", "testserver:abc", "testserver evil.test", ""]
)
def test_malformed_host_header_is_refused_without_crashing(anonymous, host):
    assert anonymous.get("/", headers={"host": host}).status_code == 400


def test_malformed_origin_is_refused_without_crashing(anonymous):
    assert login(anonymous, origin="http://[").status_code == 403


def test_login_revokes_the_previously_presented_token(anonymous):
    login(anonymous)
    first = anonymous.cookies["wallet_session"]
    login(anonymous)
    assert anonymous.cookies["wallet_session"] != first
    anonymous.cookies.clear()
    anonymous.cookies.set("wallet_session", first)
    assert anonymous.get("/api/accounts").status_code == 401


def test_flooding_the_limiter_does_not_unlock_an_active_source(monkeypatch):
    ratelimit.reset()
    monkeypatch.setattr(ratelimit, "MAX_KEYS", 3)

    class Source:
        def __init__(self, host):
            self.client = type("C", (), {"host": host})

    for host in ("a", "b", "c"):
        ratelimit.check("login", Source(host), 1)
    ratelimit.check("login", Source("d"), 1)
    with pytest.raises(Exception, match="429"):
        ratelimit.check("login", Source("c"), 1)
    ratelimit.reset()


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://it.wikipedia.org/",
        "https://169.254.169.254/latest/meta-data",
        "https://it.wikipedia.org.evil.test/",
        "https://it.wikipedia.org@evil.test/",
    ],
)
def test_lookup_refuses_unexpected_destinations(url, monkeypatch):
    def explode(*_, **__):
        raise AssertionError("outbound request")

    monkeypatch.setattr(merchant_lookup._OPENER, "open", explode)
    with pytest.raises(OSError, match="not allowed"):
        merchant_lookup.fetch_text(url)


def test_lookup_does_not_follow_redirects():
    handler = merchant_lookup._NoRedirect()
    request = urllib.request.Request("https://it.wikipedia.org/")
    assert handler.redirect_request(request, None, 302, "Found", {}, "https://evil.test/") is None


def test_newline_prefixed_formula_is_neutralised():
    assert neutralize_cell("\n=1+1") == "'\n=1+1"


def test_pdf_with_too_many_pages_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "many.pdf"
    document = canvas.Canvas(str(path))
    for _ in range(4):
        document.showPage()
    document.save()
    monkeypatch.setattr(uploads, "MAX_PDF_PAGES", 3)
    with pytest.raises(uploads.UploadRejected, match="troppe pagine"):
        uploads.check_pdf(path.read_bytes())
