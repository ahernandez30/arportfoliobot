"""swaps can keep My Position in step

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-20
"""
from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("swap_pairs", sa.Column("linked", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("swap_events", sa.Column("synced", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("swap_events", sa.Column("sold_cost", sa.Numeric(14, 4), nullable=True))


def downgrade() -> None:
    op.drop_column("swap_events", "sold_cost")
    op.drop_column("swap_events", "synced")
    op.drop_column("swap_pairs", "linked")
