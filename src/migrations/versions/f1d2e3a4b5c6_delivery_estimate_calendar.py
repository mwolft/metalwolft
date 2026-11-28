"""Add configurable delivery supplements and BOE holiday calendars.

Revision ID: f1d2e3a4b5c6
Revises: e0a1b2c3d4e5
"""
from alembic import op
import sqlalchemy as sa


revision = "f1d2e3a4b5c6"
down_revision = "e0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    duplicates = connection.execute(sa.text(
        "SELECT count(*) FROM delivery_estimate_config WHERE is_active = true"
    )).scalar_one()
    if duplicates > 1:
        raise RuntimeError("Resolve multiple active delivery configurations before migration.")

    op.add_column("delivery_estimate_config", sa.Column(
        "quantity_four_to_five_days", sa.Integer(), nullable=False, server_default="2"))
    op.add_column("delivery_estimate_config", sa.Column(
        "quantity_six_or_more_days", sa.Integer(), nullable=False, server_default="5"))
    op.add_column("delivery_estimate_config", sa.Column(
        "hinged_product_days", sa.Integer(), nullable=False, server_default="3"))
    op.create_check_constraint("ck_delivery_estimate_supplements_nonnegative", "delivery_estimate_config",
                               "quantity_four_to_five_days >= 0 AND quantity_six_or_more_days >= 0 AND hinged_product_days >= 0")
    op.create_index("uq_delivery_estimate_single_active", "delivery_estimate_config", ["is_active"],
                    unique=True, postgresql_where=sa.text("is_active = true"))
    op.create_table(
        "delivery_holiday_calendar",
        sa.Column("year", sa.Integer(), primary_key=True),
        sa.Column("boe_url", sa.String(255), nullable=False),
        sa.Column("is_complete", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "delivery_national_holiday",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("year", sa.Integer(), sa.ForeignKey("delivery_holiday_calendar.year", ondelete="CASCADE"), nullable=False),
        sa.Column("day", sa.Date(), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
    )
    op.create_index("ix_delivery_holiday_year", "delivery_national_holiday", ["year"])


def downgrade():
    op.drop_index("ix_delivery_holiday_year", table_name="delivery_national_holiday")
    op.drop_table("delivery_national_holiday")
    op.drop_table("delivery_holiday_calendar")
    op.drop_index("uq_delivery_estimate_single_active", table_name="delivery_estimate_config")
    op.drop_constraint("ck_delivery_estimate_supplements_nonnegative", "delivery_estimate_config", type_="check")
    op.drop_column("delivery_estimate_config", "hinged_product_days")
    op.drop_column("delivery_estimate_config", "quantity_six_or_more_days")
    op.drop_column("delivery_estimate_config", "quantity_four_to_five_days")
