"""Generalize asset accounts and record chain operation metadata.

Revision ID: 91d2a4c7e6bf
Revises: f4c164df5ca7
Create Date: 2026-11-20 11:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "91d2a4c7e6bf"
down_revision: Union[str, Sequence[str], None] = "f4c164df5ca7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Replace single-asset enums with network-aware text codes."""
    op.drop_constraint("uq_user_asset_account", "accounts", type_="unique")
    op.alter_column(
        "accounts",
        "asset",
        existing_type=postgresql.ENUM("BTC", name="account_asset_enum"),
        type_=sa.String(length=16),
        postgresql_using="asset::text",
    )
    op.alter_column("accounts", "user_id", existing_type=sa.UUID(), nullable=True)
    op.alter_column(
        "accounts",
        "balance_cache",
        existing_type=sa.Numeric(precision=38, scale=18),
        nullable=False,
        server_default="0",
    )
    op.add_column(
        "accounts",
        sa.Column("network", sa.String(length=32), server_default="mainnet", nullable=False),
    )
    op.add_column(
        "accounts",
        sa.Column("is_system", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_index(
        "uq_user_asset_network_account",
        "accounts",
        ["user_id", "asset", "network"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_system_asset_network_account",
        "accounts",
        ["asset", "network"],
        unique=True,
        postgresql_where=sa.text("is_system IS TRUE"),
    )

    op.add_column(
        "crypto_addresses",
        sa.Column("account_id", sa.UUID(), nullable=True),
    )
    op.add_column(
        "crypto_addresses",
        sa.Column("network", sa.String(length=32), server_default="mainnet", nullable=False),
    )
    op.alter_column(
        "crypto_addresses",
        "asset",
        existing_type=postgresql.ENUM("BTC", name="crypto_addrs_enum"),
        type_=sa.String(length=16),
        postgresql_using="asset::text",
    )
    op.execute(
        """
        UPDATE crypto_addresses AS address
        SET account_id = account.id
        FROM accounts AS account
        WHERE address.user_id = account.user_id
          AND address.asset = account.asset
        """
    )
    op.create_foreign_key(
        "fk_crypto_addresses_account_id_accounts",
        "crypto_addresses",
        "accounts",
        ["account_id"],
        ["id"],
    )

    op.drop_constraint(
        "transactions_blockchain_tx_hash_key",
        "transactions",
        type_="unique",
    )
    op.alter_column(
        "transactions",
        "tx_type",
        existing_type=postgresql.ENUM(
            "deposit",
            "withdrawal",
            "internal",
            name="tx_type_enum",
        ),
        type_=sa.String(length=32),
        postgresql_using="tx_type::text",
    )
    op.add_column(
        "transactions",
        sa.Column("asset", sa.String(length=16), server_default="BTC", nullable=False),
    )
    op.add_column(
        "transactions",
        sa.Column("network", sa.String(length=32), server_default="mainnet", nullable=False),
    )
    op.add_column(
        "transactions",
        sa.Column("status", sa.String(length=24), server_default="completed", nullable=False),
    )
    op.add_column(
        "transactions",
        sa.Column("output_index", sa.Integer(), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "transactions",
        sa.Column("destination", sa.String(length=255), nullable=True),
    )
    op.create_unique_constraint(
        "uq_transactions_idempotency_key",
        "transactions",
        ["idempotency_key"],
    )
    op.create_unique_constraint(
        "uq_chain_output",
        "transactions",
        ["asset", "network", "blockchain_tx_hash", "output_index"],
    )

    op.execute("DROP TYPE account_asset_enum")
    op.execute("DROP TYPE crypto_addrs_enum")
    op.execute("DROP TYPE tx_type_enum")


def downgrade() -> None:
    """Restore the old BTC-only schema only when newer data is absent."""
    connection = op.get_bind()
    incompatible_data = connection.execute(
        sa.text(
            """
            SELECT EXISTS (
                SELECT 1 FROM accounts
                WHERE asset <> 'BTC'
                   OR network <> 'mainnet'
                   OR is_system
                   OR user_id IS NULL
                UNION ALL
                SELECT 1 FROM crypto_addresses
                WHERE asset <> 'BTC' OR network <> 'mainnet'
                UNION ALL
                SELECT 1 FROM transactions
                WHERE asset <> 'BTC'
                   OR network <> 'mainnet'
                   OR tx_type NOT IN ('deposit', 'withdrawal', 'internal')
                   OR status <> 'completed'
                   OR output_index IS NOT NULL
                   OR idempotency_key IS NOT NULL
                   OR destination IS NOT NULL
            )
            """
        )
    ).scalar_one()
    if incompatible_data:
        raise RuntimeError(
            "Cannot downgrade while non-BTC assets, system accounts, or newer "
            "transaction types are present"
        )

    duplicate_hashes = connection.execute(
        sa.text(
            """
            SELECT EXISTS (
                SELECT blockchain_tx_hash
                FROM transactions
                WHERE blockchain_tx_hash IS NOT NULL
                GROUP BY blockchain_tx_hash
                HAVING COUNT(*) > 1
            )
            """
        )
    ).scalar_one()
    if duplicate_hashes:
        raise RuntimeError(
            "Cannot downgrade while multiple ledger entries share a chain transaction hash"
        )

    op.drop_constraint("uq_chain_output", "transactions", type_="unique")
    op.drop_constraint(
        "uq_transactions_idempotency_key",
        "transactions",
        type_="unique",
    )
    for column in ("destination", "idempotency_key", "output_index", "status", "network", "asset"):
        op.drop_column("transactions", column)

    tx_type = postgresql.ENUM(
        "deposit",
        "withdrawal",
        "internal",
        name="tx_type_enum",
    )
    tx_type.create(connection, checkfirst=True)
    op.alter_column(
        "transactions",
        "tx_type",
        existing_type=sa.String(length=32),
        type_=tx_type,
        postgresql_using="tx_type::tx_type_enum",
    )
    op.create_unique_constraint(
        "transactions_blockchain_tx_hash_key",
        "transactions",
        ["blockchain_tx_hash"],
    )

    op.drop_constraint(
        "fk_crypto_addresses_account_id_accounts",
        "crypto_addresses",
        type_="foreignkey",
    )
    op.drop_column("crypto_addresses", "account_id")
    op.drop_column("crypto_addresses", "network")
    address_asset = postgresql.ENUM("BTC", name="crypto_addrs_enum")
    address_asset.create(connection, checkfirst=True)
    op.alter_column(
        "crypto_addresses",
        "asset",
        existing_type=sa.String(length=16),
        type_=address_asset,
        postgresql_using="asset::crypto_addrs_enum",
    )

    op.drop_index("uq_user_asset_network_account", table_name="accounts")
    op.drop_index("uq_system_asset_network_account", table_name="accounts")
    op.drop_column("accounts", "is_system")
    op.drop_column("accounts", "network")
    op.alter_column("accounts", "user_id", existing_type=sa.UUID(), nullable=False)
    account_asset = postgresql.ENUM("BTC", name="account_asset_enum")
    account_asset.create(connection, checkfirst=True)
    op.alter_column(
        "accounts",
        "asset",
        existing_type=sa.String(length=16),
        type_=account_asset,
        postgresql_using="asset::account_asset_enum",
    )
    op.create_unique_constraint(
        "uq_user_asset_account",
        "accounts",
        ["user_id", "asset"],
    )
