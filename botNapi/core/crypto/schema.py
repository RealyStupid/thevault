"""Small typed data objects used to pass ledger entries into the service."""

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID


@dataclass(slots=True)
class LedgerLine:
    """One signed balance change for a single account."""

    account_id: UUID
    amount: Decimal


@dataclass(slots=True)
class LedgerTransaction:
    """The account lines that make up one double-entry ledger transaction."""

    lines: list[LedgerLine]
