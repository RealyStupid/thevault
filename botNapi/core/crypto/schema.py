from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

@dataclass(slots=True)
class LedgerLine:
    account_id: UUID
    amount: Decimal

@dataclass(slots=True)
class LedgerTransaction:
    lines: list[LedgerLine]