"""Request bodies. Every field that reaches the database is typed and bounded here."""

from datetime import date as CalendarDate

from pydantic import BaseModel, Field


class PersonInput(BaseModel):
    """Person payload."""
    name: str = Field(min_length=1, max_length=100)
    color: str = Field(default="#64748b", pattern=r"^#[0-9a-fA-F]{6}$")


class AccountInput(BaseModel):
    """New account payload."""
    name: str = Field(min_length=1, max_length=120)
    provider: str = Field(min_length=1, max_length=80)
    kind: str = "checking"
    currency: str = Field(default="EUR", pattern=r"^[A-Z]{3}$")
    group_name: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=4000)
    opening_balance_minor: int | None = None
    manual_balance_minor: int | None = None
    balance_mode: str = "ledger"
    included: bool = True


class AccountPatch(BaseModel):
    """Partial account update."""
    name: str | None = Field(default=None, min_length=1, max_length=120)
    group_name: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=4000)
    kind: str | None = None
    opening_balance_minor: int | None = None
    manual_balance_minor: int | None = None
    balance_mode: str | None = None
    included: bool | None = None


class ShareInput(BaseModel):
    """One ownership share."""
    person_id: int
    share_percent: int = Field(ge=1, le=100)


class OwnersInput(BaseModel):
    """Full set of ownership shares."""
    owners: list[ShareInput]


class FundingAccountInput(BaseModel):
    """Funding account of a payment source."""
    funding_account_id: str | None = None


class AccountDeletionConfirmation(BaseModel):
    """Name typed to confirm account deletion."""
    confirm_name: str


class ManualValueInput(BaseModel):
    """Manual valuation or capital flow."""
    account_id: str
    value_type: str
    label: str = Field(min_length=1, max_length=150)
    amount_minor: int = Field(ge=-(10**15), le=10**15)
    as_of: CalendarDate
    notes: str = Field(default="", max_length=4000)
    apply_to_total: bool = False


class MonthlyPerformanceInput(BaseModel):
    """Monthly gain or loss entry."""
    account_id: str
    amount_minor: int = Field(ge=-(10**15), le=10**15)
    as_of: CalendarDate
    label: str = Field(default="Guadagno o perdita del periodo", min_length=1, max_length=150)
    notes: str = Field(default="", max_length=4000)


class DepositInput(BaseModel):
    """Term deposit payload."""
    account_id: str
    new_bank: str | None = Field(default=None, max_length=100)
    label: str = Field(min_length=1, max_length=120)
    principal_minor: int = Field(ge=0)
    annual_rate_percent: float = Field(ge=0, le=100)
    start_date: CalendarDate
    maturity_date: CalendarDate
    tax_percent: float = Field(default=26, ge=0, le=100)
    notes: str = Field(default="", max_length=4000)


class HoldingInput(BaseModel):
    """Investment position payload."""
    account_id: str
    symbol: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=200)
    asset_type: str = "etf"
    currency: str = Field(default="EUR", pattern=r"^[A-Z]{3}$")
    quantity: str
    price_per_unit: str | None = None
    cost_minor: int | None = None
    price_date: CalendarDate | None = None
    notes: str = Field(default="", max_length=4000)


class FxInput(BaseModel):
    """Exchange rate payload."""
    code: str = Field(pattern=r"^[A-Z]{3}$")
    eur_per_unit: str
    as_of: CalendarDate


class ManualTx(BaseModel):
    """Manually entered transaction."""
    account_id: str
    date: CalendarDate
    amount_minor: int = Field(ge=-(10**15), le=10**15)
    description: str = Field(min_length=1, max_length=800)
    currency: str | None = None
    category: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=4000)
    kind: str = "ordinary"


class TxEdit(BaseModel):
    """Partial transaction update."""
    date: CalendarDate | None = None
    amount_minor: int | None = Field(default=None, ge=-(10**15), le=10**15)
    description: str | None = Field(default=None, min_length=1, max_length=800)
    category: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=4000)
    kind: str | None = None
    remember_category: bool = False
    remember_name: bool = False


class CategoryBulkApproval(BaseModel):
    """Confirmation of automatic classification."""
    confirm: bool = False


class TransactionLabelInput(BaseModel):
    """User label of a transaction."""
    display_name: str = Field(default="", max_length=120)


class CommentInput(BaseModel):
    """Transaction comment."""
    body: str = Field(min_length=1, max_length=4000)


class MappingInput(BaseModel):
    """Import column mapping."""
    mapping: dict[str, str]


class ConfirmInput(BaseModel):
    """Import rows accepted by the user."""
    accepted_ids: list[int] | None = None


class BalanceRepairApproval(BaseModel):
    """Confirmation of the balance row repair."""
    confirm: bool = False


class LinkInput(BaseModel):
    """Pair of transactions to link."""
    left_tx_id: int
    right_tx_id: int
    kind: str = "transfer"


class CapitalFlowInput(BaseModel):
    """Capital paid into or out of an investment account."""
    account_id: str
    direction: str = Field(pattern=r"^(in|out)$")
    amount_minor: int = Field(gt=0, le=10**15)
    as_of: CalendarDate
    label: str = Field(default="", max_length=150)
    notes: str = Field(default="", max_length=4000)


class ApplyFlowsInput(BaseModel):
    """Confirmation to apply pending capital flows."""
    confirm: bool = False


class SimilarInput(BaseModel):
    """Bulk edit of similar transactions."""
    field: str = Field(pattern=r"^(category|name)$")
    value: str = Field(min_length=1, max_length=120)
    include_manual: bool = False
    account_only: bool = False
    exclude_ids: list[int] = Field(default_factory=list, max_length=5000)
    remember: bool = True
    include_loose: bool = True
