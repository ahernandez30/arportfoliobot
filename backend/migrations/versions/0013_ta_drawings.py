"""technical analysis: lines the user draws on the charts

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-19
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ta_drawings",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("points", JSONB, nullable=False),
        sa.Column("color", sa.String(16), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('trend', 'hline')", name="ta_drawings_kind_check"),
    )
    op.create_index("ix_ta_drawings_user_symbol", "ta_drawings", ["user_id", "symbol"])


def downgrade() -> None:
    op.drop_table("ta_drawings")
