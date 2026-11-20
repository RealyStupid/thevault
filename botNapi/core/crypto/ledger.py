from core.crypto.schema import LedgerTransaction
from core.crypto.service.ledger_service import Transactions, TransactionLines

async def create_transaction(
    self,
    tx_type,
    tx: LedgerTransaction,
):
    self._validate(tx)

    transaction = Transactions(
        tx_type=tx_type
    )

    self.session.add(transaction)

    for line in tx.lines:

        ledger_line = TransactionLines(
            transaction=transaction,
            account_id=line.account_id,
            amount=line.amount
        )

        self.session.add(ledger_line)

    await self.session.flush()

    return transaction