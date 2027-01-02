"""Add opt-in paint consumption and recoverable issues.

Revision ID: a8c4e6f102b3
Revises: 7f4e9a1c2b3d
"""

from alembic import op
import sqlalchemy as sa


revision = "a8c4e6f102b3"
down_revision = "7f4e9a1c2b3d"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paint_consumption_config", sa.Column("automatic_consumption_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("paint_consumption_config", sa.Column("preferred_primer_reference_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_paint_config_primer_reference", "paint_consumption_config", "paint_references", ["preferred_primer_reference_id"], ["id"], ondelete="SET NULL")
    op.add_column("paint_color_links", sa.Column("is_preferred", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_index("uq_paint_color_preferred", "paint_color_links", ["commercial_color_code"], unique=True, postgresql_where=sa.text("is_preferred"), sqlite_where=sa.text("is_preferred"))
    op.add_column("paint_work_sessions", sa.Column("source", sa.String(12), nullable=False, server_default="legacy"))
    op.add_column("paint_work_sessions", sa.Column("liters_basis", sa.String(12), nullable=False, server_default="unknown"))
    op.create_check_constraint("ck_paint_work_session_source", "paint_work_sessions", "source IN ('legacy', 'manual', 'automatic')")
    op.create_check_constraint("ck_paint_work_session_liters_basis", "paint_work_sessions", "liters_basis IN ('unknown', 'actual', 'estimated')")
    op.create_table(
        "paint_auto_consumption_issues",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("treatment", sa.String(12), nullable=False),
        sa.Column("color_code", sa.String(50), nullable=False, server_default=""),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("order_id", "treatment", "color_code", name="uq_paint_auto_issue_order_treatment_color"),
        sa.CheckConstraint("treatment IN ('primer', 'enamel')", name="ck_paint_auto_issue_treatment"),
    )
    op.create_index("ix_paint_auto_issue_open", "paint_auto_consumption_issues", ["resolved_at", "order_id"])


def downgrade():
    op.drop_index("ix_paint_auto_issue_open", table_name="paint_auto_consumption_issues")
    op.drop_table("paint_auto_consumption_issues")
    op.drop_constraint("ck_paint_work_session_liters_basis", "paint_work_sessions", type_="check")
    op.drop_constraint("ck_paint_work_session_source", "paint_work_sessions", type_="check")
    op.drop_column("paint_work_sessions", "liters_basis")
    op.drop_column("paint_work_sessions", "source")
    op.drop_index("uq_paint_color_preferred", table_name="paint_color_links")
    op.drop_column("paint_color_links", "is_preferred")
    op.drop_constraint("fk_paint_config_primer_reference", "paint_consumption_config", type_="foreignkey")
    op.drop_column("paint_consumption_config", "preferred_primer_reference_id")
    op.drop_column("paint_consumption_config", "automatic_consumption_enabled")
