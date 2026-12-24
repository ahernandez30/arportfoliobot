"""SPY and TLT bid/ask quotes around the close (read-only record of what a trade at the close costs)

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-24
"""
from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "close_quotes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("slot", sa.Integer, nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bid", sa.Float),
        sa.Column("ask", sa.Float),
        sa.Column("last", sa.Float),
        sa.Column("last_trade_at", sa.DateTime(timezone=True)),
        sa.Column("spread_bp", sa.Float),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("note", sa.String(40), nullable=False, server_default=""),
        sa.UniqueConstraint("day", "symbol", "slot", name="close_quotes_once"),
    )


def downgrade() -> None:
    op.drop_table("close_quotes")
