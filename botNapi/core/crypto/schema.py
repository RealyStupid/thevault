"""Small typed domain objects passed between asset managers and the ledger.

These dataclasses are in-memory inputs to ledger operations, not HTTP request
models and not SQLAlchemy records. HTTP validation lives in the API schema
modules, while persisted accounting rows live in ``models``.
"""

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID


@dataclass(slots=True)
class LedgerLine:
    """One signed balance change for a single account.

    Positive amounts credit an account and negative amounts debit it. Lines
    are denominated in the asset and network specified by their enclosing
    ``LedgerTransaction`` call.
    """

    account_id: UUID
    amount: Decimal


@dataclass(slots=True)
class LedgerTransaction:
    """The account lines that make up one double-entry ledger transaction.

    The ledger service requires at least two lines whose signed amounts sum
    exactly to zero. A transaction can contain more than two lines when an
    operation affects several accounts, such as a fee or a clearing account.
    """

    lines: list[LedgerLine]
