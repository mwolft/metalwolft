"""Add optional idempotency key to paint movements.

Revision ID: e9f0a1b2c3d4
Revises: d8e9f0a1b2c3
"""

from alembic import op
import sqlalchemy as sa


revision = "e9f0a1b2c3d4"
down_revision = "d8e9f0a1b2c3"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paint_movements", sa.Column("request_key", sa.String(64), nullable=True))
    op.create_index("uq_paint_movements_request_key", "paint_movements", ["request_key"], unique=True)


def downgrade():
    op.drop_index("uq_paint_movements_request_key", table_name="paint_movements")
    op.drop_column("paint_movements", "request_key")
