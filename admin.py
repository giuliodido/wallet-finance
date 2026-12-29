"""Console-only administration: backup and password reset. Not reachable over HTTP."""

import argparse
import getpass
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from app.db.database import DATA_DIR, SessionLocal, engine
from app.db.models import init_wallet
from app.security.credentials import update_password


def backup_to(destination: str) -> Path:
    """Write a verified SQLite backup to destination. Raises FileExistsError if it already exists."""
    init_wallet()
    path = Path(destination).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError("Backup già esistente: scegli un nome nuovo")
    origin = engine.raw_connection()
    output = sqlite3.connect(str(path))
    try:
        origin.driver_connection.backup(output)
        output.execute("DELETE FROM auth_sessions")
        output.commit()
        if output.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Il backup non ha superato il controllo d'integrità")
    finally:
        origin.close()
        output.close()
    return path


def reset_password() -> None:
    """Set a new password from an interactive console. Raises RuntimeError without a TTY."""
    if not sys.stdin.isatty():
        raise RuntimeError("Il reset è disponibile solo da una console interattiva")
    init_wallet()
    first = getpass.getpass("Nuova password (almeno 12 caratteri): ")
    if first != getpass.getpass("Ripeti la password: "):
        raise ValueError("Le due password non coincidono")
    with SessionLocal() as db:
        result = update_password(db, first)
    print("Password aggiornata, sessioni precedenti revocate. Codici di recupero (mostrati solo ora):")
    for code in result["recovery_codes"]:
        print("  " + code)


def main() -> None:
    """Parse the command line and run the requested administration action."""
    parser = argparse.ArgumentParser(description="Wallet local administration")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("backup", help="verified SQLite backup").add_argument("--output")
    sub.add_parser("reset-password", help="reset credentials from this console")
    args = parser.parse_args()
    if args.action == "backup":
        default = DATA_DIR / "backups" / f"wallet-{datetime.now():%Y%m%d-%H%M%S-%f}.sqlite3"
        print("Backup verificato (non cifrato):", backup_to(args.output or str(default)))
    else:
        reset_password()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, FileExistsError) as exc:
        print("Errore:", exc, file=sys.stderr)
        raise SystemExit(1)
