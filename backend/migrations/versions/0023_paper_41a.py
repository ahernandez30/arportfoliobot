"""41A on paper, separate from plain-1.0: its run, the prices each day used, and the day-by-day log

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-24
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "paper_41a_run",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("version", sa.String(32), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("start_day", sa.Date),
        sa.Column("status", sa.String(16), nullable=False, server_default="starting"),
        sa.Column("detail", sa.Text, nullable=False, server_default=""),
        sa.Column("said", sa.String(200), nullable=False, server_default=""),
        sa.Column("picks", JSONB, nullable=False),
        sa.Column("checks", JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id = 1", name="paper_41a_run_only_one"),
    )
    op.create_table(
        "paper_41a_inputs",
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("data", JSONB, nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )
    op.create_table(
        "paper_41a_days",
        sa.Column("day", sa.Date, sa.ForeignKey("paper_41a_inputs.day"), primary_key=True),
        sa.Column("paper", JSONB),
        sa.Column("decision", JSONB, nullable=False),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("hash", sa.String(64), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )


def downgrade() -> None:
    op.drop_table("paper_41a_days")
    op.drop_table("paper_41a_inputs")
    op.drop_table("paper_41a_run")
