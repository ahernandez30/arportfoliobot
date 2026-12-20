"""swaps: groups of up to twelve contracts (snapshots across the watchlist)

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-20
"""
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("swap_legs_key_check", "swap_legs", type_="check")
    op.create_check_constraint("swap_legs_key_check", "swap_legs", "key ~ '^[a-l]$'")


def downgrade() -> None:
    op.drop_constraint("swap_legs_key_check", "swap_legs", type_="check")
    op.create_check_constraint("swap_legs_key_check", "swap_legs", "key IN ('a', 'b', 'c', 'd', 'e')")
