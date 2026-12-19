"""my position: the user's holdings (cash, shares, option contracts), valued live

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-19
"""
from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "holdings",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False, server_default=""),
        sa.Column("option_type", sa.String(4)),
        sa.Column("strike", sa.Numeric(12, 3)),
        sa.Column("expiration", sa.Date),
        sa.Column("quantity", sa.Numeric(18, 4), nullable=False),
        sa.Column("cost", sa.Numeric(14, 4)),
        sa.Column("label", sa.String(80), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('cash', 'stock', 'option')", name="holdings_kind_check"),
        sa.CheckConstraint(
            "(kind = 'option' AND option_type IN ('call', 'put') AND strike > 0 AND expiration IS NOT NULL AND symbol <> '')"
            " OR (kind = 'stock' AND option_type IS NULL AND strike IS NULL AND expiration IS NULL AND symbol <> '')"
            " OR (kind = 'cash' AND option_type IS NULL AND strike IS NULL AND expiration IS NULL)",
            name="holdings_contract_check",
        ),
        sa.CheckConstraint("quantity > 0", name="holdings_quantity_check"),
        sa.CheckConstraint("cost IS NULL OR cost >= 0", name="holdings_cost_check"),
    )


def downgrade() -> None:
    op.drop_table("holdings")
