"""Expected domain failures raised by crypto and ledger operations.

Routes translate these errors into appropriate HTTP responses. Keeping them
separate from SQLAlchemy and transport exceptions lets callers distinguish
invalid accounting requests from failures of the database or Bitcoin node.
"""


class LedgerError(Exception):
    """Base type for errors that represent a rejected domain operation."""

    pass


class LedgerUnbalancedError(LedgerError):
    """Raised when the signed amounts in a journal transaction do not sum to zero."""

    pass


class InvalidLedgerTransactionError(LedgerError):
    """Raised when ledger input violates a transaction or account rule."""

    pass


class AccountNotFoundError(LedgerError):
    """Raised when an operation references an absent or inaccessible account."""

    pass


class InsufficientFundsError(LedgerError):
    """Raised when a customer balance cannot cover the requested debit."""

    pass


class UnsupportedAssetError(LedgerError):
    """Raised when no chain manager is registered for the requested asset."""

    pass


class BitcoinBackendError(LedgerError):
    """Raised when Bitcoin Core RPC fails or returns unusable chain data."""

    pass
