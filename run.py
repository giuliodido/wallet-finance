"""Starts Wallet on the loopback interface."""

import argparse
import secrets

import uvicorn

from app.db.database import SessionLocal
from app.db.models import init_wallet
from app.security.credentials import credentials, update_password
from app.security.logs import configure_logging


def ensure_password() -> None:
    """Create and print the initial password if none is configured."""
    init_wallet()
    with SessionLocal() as db:
        if credentials(db):
            return
        password = secrets.token_urlsafe(18)
        update_password(db, password)
    print("Nessuna password configurata. Password iniziale, mostrata solo ora:")
    print(f"    {password}")
    print("Cambiala da Impostazioni e conserva i nuovi codici di recupero.")


def main() -> None:
    """Start the server on the loopback interface."""
    parser = argparse.ArgumentParser(description="Wallet private finance server")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be between 1024 and 65535")
    ensure_password()
    configure_logging()
    print(f"Wallet: http://127.0.0.1:{args.port}")
    # Loopback only: remote access goes through a private reverse proxy (Tailscale Serve).
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=args.port,
        proxy_headers=False,
        server_header=False,
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
