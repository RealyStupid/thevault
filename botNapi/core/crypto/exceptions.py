"""Domain exceptions raised when a ledger operation cannot be completed."""


class LedgerError(Exception):
    """Base class for expected ledger validation and account errors."""

    pass


class LedgerUnbalancedError(LedgerError):
    """Raised when the signed amounts in a transaction do not sum to zero."""

    pass


class InvalidLedgerTransactionError(LedgerError):
    """Raised when a transaction does not contain enough account lines."""

    pass


class AccountNotFoundError(LedgerError):
    """Raised when a transaction references an account that does not exist."""

    pass


class InsufficientFundsError(LedgerError):
    """Raised when an account cannot cover a requested debit."""

    pass


class UnsupportedAssetError(LedgerError):
    """Raised when no chain adapter is registered for an asset."""

    pass


class BitcoinBackendError(LedgerError):
    """Raised when Bitcoin Core cannot safely service a chain request."""

    pass
