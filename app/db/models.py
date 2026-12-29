"""Additional household models, separate from legacy transaction schema."""

from datetime import date as DateValue
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base, engine


def utcnow():
    """Return the current time as an aware UTC datetime."""
    return datetime.now(timezone.utc)


class Person(Base):
    """Household member used as an ownership label."""
    __tablename__ = "people"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    color: Mapped[str] = mapped_column(String(7), nullable=False, default="#64748b")


class AccountDetails(Base):
    """Presentation and balance settings of an account."""
    __tablename__ = "account_details"
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False, default="checking")
    group_name: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    included: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    balance_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="ledger")
    manual_balance_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Ownership(Base):
    """Percentage share of an account held by a person."""
    __tablename__ = "ownership"
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"), primary_key=True)
    share_percent: Mapped[int] = mapped_column(Integer, nullable=False)


class PaymentSourceLink(Base):
    """User-selected funding account for a virtual payment source."""

    __tablename__ = "payment_source_links"
    source_account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), primary_key=True
    )
    funding_account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), nullable=False
    )


class MerchantNameRule(Base):
    """Explicit user display-name mapping, independent of original bank text."""

    __tablename__ = "merchant_name_rules"
    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)


class Deposit(Base):
    """Term deposit linked to an account."""
    __tablename__ = "deposits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    principal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    annual_rate_percent: Mapped[float] = mapped_column(Numeric(10, 5), nullable=False)
    start_date: Mapped[DateValue] = mapped_column(Date, nullable=False)
    maturity_date: Mapped[DateValue] = mapped_column(Date, nullable=False)
    tax_percent: Mapped[float] = mapped_column(Numeric(10, 5), nullable=False, default=26)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")


class Holding(Base):
    """Investment position linked to an account."""
    __tablename__ = "holdings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), nullable=False, index=True
    )
    symbol: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    asset_type: Mapped[str] = mapped_column(String(30), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    quantity: Mapped[str] = mapped_column(String(50), nullable=False)
    cost_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    price_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    unit_price: Mapped[str | None] = mapped_column(String(80), nullable=True)
    price_date: Mapped[DateValue | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")


class FxRate(Base):
    """Manually entered EUR exchange rate."""
    __tablename__ = "fx_rates"
    code: Mapped[str] = mapped_column(String(3), primary_key=True)
    eur_per_unit: Mapped[str] = mapped_column(String(40), nullable=False)
    as_of: Mapped[DateValue] = mapped_column(Date, nullable=False)


class ImportBatch(Base):
    """Uploaded statement awaiting preview or confirmation."""
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.account_id"), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="preview")
    headers_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    raw_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    mapping_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    warnings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ImportRow(Base):
    """Parsed row of an import batch."""
    __tablename__ = "import_rows"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)
    date: Mapped[DateValue | None] = mapped_column(Date, nullable=True)
    amount_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="new")
    issue: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True)


class WalletCredential(Base):
    """One shared Wallet login, separate from permanent cryptographic server key."""

    __tablename__ = "wallet_credentials"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    recovery_hashes_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SecurityQuestions(Base):
    """Recovery questions with hashed answers."""
    __tablename__ = "security_questions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    question_one: Mapped[str] = mapped_column(String(200), nullable=False)
    question_two: Mapped[str] = mapped_column(String(200), nullable=False)
    answer_one_hash: Mapped[str] = mapped_column(Text, nullable=False)
    answer_two_hash: Mapped[str] = mapped_column(Text, nullable=False)


class AuthSession(Base):
    """Server-side session: only the SHA-256 of the cookie token is stored."""

    __tablename__ = "auth_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    csrf: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class ManualSnapshot(Base):
    """A user-entered valuation, not a financial transaction. Historical annotations
    never silently change ledger cashflows or make the portfolio double-count holdings.
    """

    __tablename__ = "manual_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), nullable=False, index=True
    )
    value_type: Mapped[str] = mapped_column(String(30), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    as_of: Mapped[DateValue] = mapped_column(Date, nullable=False)
    label: Mapped[str] = mapped_column(String(150), nullable=False)
    applied_to_balance: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ImportProfile(Base):
    """Explicitly approved column map for one institution and one header layout."""

    __tablename__ = "import_profiles"
    provider: Mapped[str] = mapped_column(String(100), primary_key=True)
    header_signature: Mapped[str] = mapped_column(String(64), primary_key=True)
    mapping_json: Mapped[str] = mapped_column(Text, nullable=False)
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TransactionLabel(Base):
    """A user-friendly display name; leaves the bank statement and fingerprint intact."""

    __tablename__ = "transaction_labels"
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), primary_key=True
    )
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CategoryRule(Base):
    """User-approved learned classification for one normalized description."""

    __tablename__ = "category_rules"
    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AccountIdentifier(Base):
    """Privacy-preserving issuer/account association, confirmed by the user.
    Account number/IBAN is never stored in cleartext.
    """

    __tablename__ = "account_identifiers"
    issuer: Mapped[str] = mapped_column(String(50), primary_key=True)
    identifier_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), nullable=False, unique=True
    )
    last4: Mapped[str] = mapped_column(String(4), nullable=False)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ImportIdentity(Base):
    """Hashed account identifier detected in a statement."""
    __tablename__ = "import_identities"
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), primary_key=True
    )
    issuer: Mapped[str] = mapped_column(String(50), nullable=False)
    identifier_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    last4: Mapped[str] = mapped_column(String(4), nullable=False)


class TransactionComment(Base):
    """Free-text note on a transaction."""
    __tablename__ = "transaction_comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MovementLink(Base):
    """Confirmed pairing of two transactions, such as a transfer."""
    __tablename__ = "movement_links"
    __table_args__ = (UniqueConstraint("left_tx_id", "right_tx_id", name="uq_movement_pair"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    left_tx_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"), nullable=False)
    right_tx_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)  # transfer or paypal_mirror
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BulkEditBatch(Base):
    """One user-approved 'apply to similar movements' operation, kept so it can be undone."""

    __tablename__ = "bulk_edit_batches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    field: Mapped[str] = mapped_column(String(20), nullable=False)  # category | name
    value: Mapped[str] = mapped_column(String(160), nullable=False)
    match_key: Mapped[str] = mapped_column(String(200), nullable=False)
    source_transaction_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rule_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    rule_previous: Mapped[str | None] = mapped_column(String(160), nullable=True)
    rule_existed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BulkEditItem(Base):
    """Previous and new value of one transaction in a bulk edit."""
    __tablename__ = "bulk_edit_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("bulk_edit_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)


def init_wallet():
    # New installation: create the extended tables in addition to the original
    # accounts and transactions. Existing SQLite files remain readable.
    """Create any missing tables."""
    Base.metadata.create_all(bind=engine)


class CardCycle(Base):
    """One monthly settlement of a card (American Express): bank debit <-> card payment row <-> itemised charges.
    Additive table; source transactions are never altered except the reversible spending flags."""

    __tablename__ = "card_cycles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    card_account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.account_id", ondelete="CASCADE"), nullable=False, index=True
    )
    payment_tx_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"), nullable=False, unique=True)
    bank_tx_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True, index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="exact"
    )  # exact | partial | dismissed
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    period_start: Mapped[DateValue | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[DateValue | None] = mapped_column(Date, nullable=True)
    flags_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CardCycleItem(Base):
    """Card purchase that belongs to a billing cycle."""
    __tablename__ = "card_cycle_items"
    cycle_id: Mapped[int] = mapped_column(ForeignKey("card_cycles.id", ondelete="CASCADE"), primary_key=True)
    tx_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"), primary_key=True, unique=True)
