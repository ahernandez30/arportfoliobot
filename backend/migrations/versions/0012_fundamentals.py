"""fundamentals: periodic research on the watchlist tickers, with summaries

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-19
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fundamentals_config",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("interval_minutes", sa.BigInteger, nullable=False, server_default="60"),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_result", postgresql.JSONB, nullable=False, server_default="{}"),
    )
    op.create_table(
        "fundamental_items",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False, index=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("source_key", sa.String(200), nullable=False),
        sa.Column("title", sa.String(400), nullable=False),
        sa.Column("body", sa.Text, nullable=False, server_default=""),
        sa.Column("url", sa.String(1000), nullable=False, server_default=""),
        sa.Column("source", sa.String(80), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_date", sa.Date),
        sa.Column("data", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("summary", sa.Text, nullable=False, server_default=""),
        sa.Column("sentiment", sa.String(8)),
        sa.Column("importance", sa.BigInteger),
        sa.Column("summarized", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "kind", "source_key", name="fundamental_items_unique"),
        sa.CheckConstraint("kind IN ('news', 'rating', 'earnings', 'filing', 'insider', 'event')", name="fundamental_items_kind_check"),
        sa.CheckConstraint("sentiment IS NULL OR sentiment IN ('bullish', 'bearish', 'neutral')", name="fundamental_items_sentiment_check"),
    )
    op.create_index("fundamental_items_user_time", "fundamental_items", ["user_id", "published_at"])
    op.create_table(
        "fundamental_snapshots",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("symbol", sa.String(16), primary_key=True),
        sa.Column("data", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("fundamental_snapshots")
    op.drop_index("fundamental_items_user_time", table_name="fundamental_items")
    op.drop_table("fundamental_items")
    op.drop_table("fundamentals_config")
