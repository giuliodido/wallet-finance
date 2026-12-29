"""SQLite models and connection lifecycle for the private Wallet API."""

import os
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_URL = os.getenv("WALLET_DATABASE_URL", f"sqlite:///{DATA_DIR / 'wallet.sqlite3'}")
if not DATABASE_URL.startswith("sqlite:///"):
    raise RuntimeError("Only a local SQLite database is supported in this version")
# Safety guard: automated tests (which drop and recreate tables) must never be bound to
# the real database file, even if the test configuration is accidentally bypassed.
_REAL_DB = (DATA_DIR / "wallet.sqlite3").resolve()
if "pytest" in __import__("sys").modules or os.getenv("WALLET_PYTEST_ACTIVE"):
    _target = Path(DATABASE_URL[len("sqlite:///") :]).expanduser()
    if _target.resolve() == _REAL_DB:
        raise RuntimeError(
            "Refusing to run tests against the real Wallet database: "
            "set WALLET_DATABASE_URL to a disposable file."
        )
engine = create_engine(
    DATABASE_URL, connect_args={"check_same_thread": False}, pool_pre_ping=True, hide_parameters=True
)


@event.listens_for(engine, "connect")
def configure_sqlite(dbapi_connection, _):
    """Enable foreign keys and a busy timeout on every new SQLite connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""
    pass


class Account(Base):
    """Ledger account; balances are stored in integer minor units."""
    __tablename__ = "accounts"
    account_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    is_virtual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    opening_balance_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class Transaction(Base):
    """Single movement on an account."""
    __tablename__ = "transactions"
    __table_args__ = (UniqueConstraint("fingerprint", name="uq_transaction_fingerprint"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.account_id"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    source_details: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default="ordinary")
    excluded_from_spending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    linked_transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True)
    reconciliation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unmatched")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


SessionLocal = sessionmaker(bind=engine, autoflush=True, expire_on_commit=False)


def get_db():
    """Yield a request-scoped database session."""
    with SessionLocal() as session:
        yield session
