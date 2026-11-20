"""Persist operator-triggered asset reconciliation reports.

Revision ID: c8d13f7a42b1
Revises: 91d2a4c7e6bf
Create Date: 2026-11-20 13:57:16.019000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "c8d13f7a42b1"
down_revision: Union[str, Sequence[str], None] = "91d2a4c7e6bf"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the audit table for persisted reconciliation snapshots."""
    op.create_table(
        "reconciliation_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("asset", sa.String(length=16), nullable=False),
        sa.Column("network", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("initiated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["initiated_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reconciliation_runs_asset_network_created_at",
        "reconciliation_runs",
        ["asset", "network", "created_at"],
    )


def downgrade() -> None:
    """Remove saved reconciliation reports."""
    op.drop_index(
        "ix_reconciliation_runs_asset_network_created_at",
        table_name="reconciliation_runs",
    )
    op.drop_table("reconciliation_runs")
