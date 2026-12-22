"""IV Hawk: contracts the user added to it, and what it last said about each contract

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hawk_contracts",
        sa.Column("user_id", sa.BigInteger, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("contract", sa.String(32), primary_key=True),
        sa.Column("added", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("alert_state", JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("hawk_contracts")
