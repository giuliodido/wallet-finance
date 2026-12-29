"""Application factory."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.db.database import SessionLocal
from app.db.models import init_wallet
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
from app.security.http import SecurityMiddleware
from app.services.parsers import amex

STATIC_DIR = Path(__file__).resolve().parent / "static"
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Create tables and reconcile card cycles at startup."""
    init_wallet()
    try:
        with SessionLocal() as db:
            amex.reconcile_cards(db)
    except Exception:
        logger.exception("card reconciliation skipped at startup")
    yield


def create_app() -> FastAPI:
    """Build the FastAPI application with middleware, error handlers and routers."""
    app = FastAPI(title="Wallet", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(SecurityMiddleware)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError):
        # The default handler echoes the submitted values, passwords included.
        errors = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, exc: Exception):
        logger.error("unhandled error", exc_info=exc)
        return JSONResponse(
            {"detail": "Errore inatteso del server: l’operazione non è stata completata."}, status_code=500
        )

    for module in (
        auth,
        people,
        accounts,
        investments,
        assets,
        analytics,
        transactions,
        imports,
        reconciliation,
        backup,
    ):
        app.include_router(module.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
