"""Add editable paint consumption rates.

Revision ID: c7e8f901a2b3
Revises: e9f0a1b2c3d4
"""

from alembic import op
import sqlalchemy as sa


revision = "c7e8f901a2b3"
down_revision = "e9f0a1b2c3d4"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paint_consumption_config",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enamel_liters_per_unit", sa.Numeric(8, 3), nullable=False),
        sa.Column("primer_liters_per_unit", sa.Numeric(8, 3), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_paint_consumption_singleton"),
        sa.CheckConstraint(
            "enamel_liters_per_unit > 0 AND primer_liters_per_unit > 0",
            name="ck_paint_consumption_rates_positive",
        ),
    )
    op.execute(
        "INSERT INTO paint_consumption_config "
        "(id, enamel_liters_per_unit, primer_liters_per_unit) VALUES (1, 0.600, 0.600)"
    )


def downgrade():
    op.drop_table("paint_consumption_config")
