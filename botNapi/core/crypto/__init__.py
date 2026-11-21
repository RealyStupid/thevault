"""Bitcoin and ledger domain logic used by the application's crypto routes.

The package separates shared double-entry accounting from asset-specific
network operations. Public modules are imported explicitly; this package
initializer intentionally does not re-export their classes or functions.
"""
