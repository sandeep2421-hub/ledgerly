"""add transaction reversal_of

Revision ID: a1b2c3d4e5f6
Revises: 617ca90e50e0
Create Date: 2026-12-30 23:21:00.000000
"""
import sqlalchemy as sa
from alembic import op

revision = "a1b2c3d4e5f6"
down_revision = "617ca90e50e0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE txn_kind ADD VALUE IF NOT EXISTS 'reversal'")
    op.add_column("transactions", sa.Column("reversal_of", sa.UUID(), nullable=True))
    op.create_unique_constraint("uq_transactions_reversal_of", "transactions", ["reversal_of"])
    op.create_foreign_key("fk_transactions_reversal_of", "transactions", "transactions", ["reversal_of"], ["id"])


def downgrade() -> None:
    op.drop_constraint("fk_transactions_reversal_of", "transactions", type_="foreignkey")
    op.drop_constraint("uq_transactions_reversal_of", "transactions", type_="unique")
    op.drop_column("transactions", "reversal_of")
