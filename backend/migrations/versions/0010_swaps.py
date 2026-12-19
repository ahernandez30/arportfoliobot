"""swaps: option pairs to rotate capital between, their swaps, intraday marks and daily volatility

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-19
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "swap_pairs",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="active"),
        *[c for leg in ("a", "b") for c in (
            sa.Column(f"{leg}_underlying", sa.String(16), nullable=False),
            sa.Column(f"{leg}_type", sa.String(4), nullable=False),
            sa.Column(f"{leg}_strike", sa.Numeric(12, 3), nullable=False),
            sa.Column(f"{leg}_expiration", sa.Date, nullable=False),
            sa.Column(f"{leg}_contract", sa.String(32), nullable=False),
        )],
        sa.Column("held", sa.String(1), nullable=False, server_default="a"),
        sa.Column("home_qty", sa.BigInteger, nullable=False),
        sa.Column("held_qty", sa.BigInteger, nullable=False),
        sa.Column("ref_qty", sa.BigInteger, nullable=False),
        sa.Column("cash", sa.Numeric(16, 2), nullable=False, server_default="0"),
        sa.Column("a_cost", sa.Numeric(12, 4)),
        sa.Column("alert_usd", sa.Numeric(14, 2), nullable=False, server_default="1000"),
        sa.Column("fee_per_contract", sa.Numeric(8, 2), nullable=False, server_default="0"),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('active', 'archived')", name="swap_pairs_status_check"),
        sa.CheckConstraint("held IN ('a', 'b')", name="swap_pairs_held_check"),
        sa.CheckConstraint("a_type IN ('call', 'put') AND b_type IN ('call', 'put')", name="swap_pairs_type_check"),
        sa.CheckConstraint("home_qty > 0 AND held_qty >= 0 AND ref_qty >= 0", name="swap_pairs_qty_check"),
    )
    op.create_table(
        "swap_events",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("pair_id", sa.BigInteger, sa.ForeignKey("swap_pairs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("from_leg", sa.String(1), nullable=False),
        sa.Column("sold_qty", sa.BigInteger, nullable=False),
        sa.Column("sold_price", sa.Numeric(12, 4), nullable=False),
        sa.Column("bought_qty", sa.BigInteger, nullable=False),
        sa.Column("bought_price", sa.Numeric(12, 4), nullable=False),
        sa.Column("fees", sa.Numeric(12, 2), nullable=False),
        sa.Column("cash_change", sa.Numeric(16, 2), nullable=False),
        sa.Column("prev_held_qty", sa.BigInteger, nullable=False),
        sa.Column("prev_ref_qty", sa.BigInteger, nullable=False),
        sa.Column("prev_home_qty", sa.BigInteger, nullable=False),
        sa.Column("note", sa.String(200), nullable=False, server_default=""),
    )
    op.create_index("swap_events_pair", "swap_events", ["pair_id", "at"])
    op.create_table(
        "swap_marks",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("pair_id", sa.BigInteger, sa.ForeignKey("swap_pairs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("time", sa.BigInteger, primary_key=True),
        sa.Column("held", sa.String(1), nullable=False),
        *[sa.Column(n, sa.Float) for n in ("a_bid", "a_ask", "b_bid", "b_ask", "a_iv", "b_iv", "edge")],
    )
    op.create_table(
        "option_iv_marks",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("contract", sa.String(32), primary_key=True),
        sa.Column("day", sa.Date, primary_key=True),
        *[sa.Column(n, sa.Float) for n in ("iv", "price", "underlying", "open_interest", "volume")],
        sa.Column("source", sa.String(8), nullable=False),
        sa.CheckConstraint("source IN ('close', 'live')", name="option_iv_marks_source_check"),
    )


def downgrade() -> None:
    op.drop_table("option_iv_marks")
    op.drop_table("swap_marks")
    op.drop_index("swap_events_pair", table_name="swap_events")
    op.drop_table("swap_events")
    op.drop_table("swap_pairs")
