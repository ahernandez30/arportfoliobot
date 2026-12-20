"""LEAPS engine: long-dated calls from the cash pile, on pullbacks (paper)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-20
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "leaps_config",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("pile_cash", sa.Numeric(16, 2), nullable=False, server_default="0"),
        sa.Column("base_pct", sa.Float, nullable=False, server_default="10"),
        sa.Column("max_pct", sa.Float, nullable=False, server_default="25"),
        sa.Column("max_open", sa.Integer, nullable=False, server_default="5"),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_result", JSONB, nullable=False, server_default="{}"),
    )
    op.create_table(
        "leaps_positions",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("contract", sa.String(32), nullable=False),
        sa.Column("strike", sa.Numeric(12, 3), nullable=False),
        sa.Column("expiration", sa.Date, nullable=False),
        sa.Column("qty", sa.Integer, nullable=False),
        sa.Column("entry_price", sa.Numeric(12, 4), nullable=False),
        sa.Column("entry_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opened_dte", sa.Integer, nullable=False),
        sa.Column("opened_otm_pct", sa.Float, nullable=False),
        sa.Column("support", sa.Numeric(12, 4)),
        sa.Column("status", sa.String(8), nullable=False, server_default="open"),
        sa.Column("exit_price", sa.Numeric(12, 4)),
        sa.Column("exit_at", sa.DateTime(timezone=True)),
        sa.Column("exit_reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("invested", sa.Numeric(16, 2), nullable=False),
        sa.Column("returned", sa.Numeric(16, 2), nullable=False, server_default="0"),
        sa.Column("rolls", sa.Integer, nullable=False, server_default="0"),
        sa.Column("state", JSONB, nullable=False, server_default="{}"),
        sa.CheckConstraint("status IN ('open', 'closed')", name="leaps_positions_status_check"),
    )
    op.create_table(
        "leaps_events",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("position_id", sa.BigInteger, sa.ForeignKey("leaps_positions.id", ondelete="CASCADE")),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("text", sa.String(500), nullable=False),
        sa.Column("detail", JSONB, nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_table("leaps_events")
    op.drop_table("leaps_positions")
    op.drop_table("leaps_config")
