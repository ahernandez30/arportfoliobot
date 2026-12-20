"""My Position's value after each close (capital-over-time chart)

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-20
"""
from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "position_snapshots",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("total", sa.Numeric(18, 2), nullable=False),
        sa.Column("cash", sa.Numeric(18, 2), nullable=False),
        sa.Column("invested", sa.Numeric(18, 2), nullable=False),
        sa.Column("gain", sa.Numeric(18, 2)),
    )


def downgrade() -> None:
    op.drop_table("position_snapshots")
