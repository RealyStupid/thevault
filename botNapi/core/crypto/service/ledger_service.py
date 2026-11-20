from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from models import (
    Accounts, 
    Transactions,
    TransactionLines, 
)

from core.crypto.schema import LedgerTransaction
from core.crypto.exceptions import LedgerUnbalancedError

class LedgerService:
    def __init__(self, session: AsyncSession):
        self.session = session

    # we loop through the entries, add them to the total
    # TOTAL MUST ALWAYS = 0 OR SOMTHING REALLY BAD HAS HAPPENED
    def validate(self, tx: LedgerTransaction) -> None:
        total = sum(line.amount for line in tx.lines)

        if(total != Decimal("0")):
            raise LedgerUnbalancedError(f"Transaction unbalanced: {total}")