"""swap automation: paper books, auto swaps and rolls, contract scanner, notifications (push and email)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-19
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("swap_pairs", sa.Column("book", sa.String(8), nullable=False, server_default="real"))
    op.add_column("swap_pairs", sa.Column("auto", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("swap_pairs", sa.Column("source_id", sa.BigInteger, sa.ForeignKey("swap_pairs.id", ondelete="SET NULL")))
    op.add_column("swap_pairs", sa.Column("roll_at_dte", sa.BigInteger, nullable=False, server_default="90"))
    op.add_column("swap_pairs", sa.Column("alert_state", postgresql.JSONB, nullable=False, server_default="{}"))
    op.add_column("swap_pairs", sa.Column("last_auto_at", sa.DateTime(timezone=True)))
    op.create_check_constraint("swap_pairs_book_check", "swap_pairs", "book IN ('real', 'paper')")
    op.add_column("swap_legs", sa.Column("opened_dte", sa.BigInteger))
    op.add_column("swap_legs", sa.Column("opened_otm_pct", sa.Float))
    op.add_column("swap_events", sa.Column("kind", sa.String(8), nullable=False, server_default="swap"))
    op.add_column("swap_events", sa.Column("auto", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("swap_events", sa.Column("detail", postgresql.JSONB, nullable=False, server_default="{}"))
    op.create_table(
        "swap_candidates",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("pair_id", sa.BigInteger, sa.ForeignKey("swap_pairs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("contract", sa.String(32), nullable=False),
        sa.Column("underlying", sa.String(16), nullable=False),
        sa.Column("option_type", sa.String(4), nullable=False),
        sa.Column("strike", sa.Numeric(12, 3), nullable=False),
        sa.Column("expiration", sa.Date, nullable=False),
        sa.Column("data", postgresql.JSONB, nullable=False),
        sa.Column("score", sa.Float, nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="new"),
        sa.Column("found_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("pair_id", "contract", name="swap_candidates_unique"),
        sa.CheckConstraint("status IN ('new', 'dismissed', 'added')", name="swap_candidates_status_check"),
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("url", sa.String(200), nullable=False, server_default="/swaps"),
        sa.Column("read", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("delivery", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("notifications_user_created", "notifications", ["user_id", "created_at"])
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("endpoint", sa.Text, nullable=False, unique=True),
        sa.Column("p256dh", sa.String(200), nullable=False),
        sa.Column("auth", sa.String(100), nullable=False),
        sa.Column("user_agent", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "server_secrets",
        sa.Column("name", sa.String(40), primary_key=True),
        sa.Column("value_enc", sa.LargeBinary, nullable=False),
        sa.Column("public", sa.Text, nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("server_secrets")
    op.drop_table("push_subscriptions")
    op.drop_index("notifications_user_created", table_name="notifications")
    op.drop_table("notifications")
    op.drop_table("swap_candidates")
    for c in ("detail", "auto", "kind"):
        op.drop_column("swap_events", c)
    for c in ("opened_otm_pct", "opened_dte"):
        op.drop_column("swap_legs", c)
    op.drop_constraint("swap_pairs_book_check", "swap_pairs", type_="check")
    for c in ("last_auto_at", "alert_state", "roll_at_dte", "source_id", "auto", "book"):
        op.drop_column("swap_pairs", c)
