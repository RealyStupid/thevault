class LedgerError(Exception):
    pass


class LedgerUnbalancedError(LedgerError):
    pass


class AccountNotFoundError(LedgerError):
    pass


class InsufficientFundsError(LedgerError):
    pass