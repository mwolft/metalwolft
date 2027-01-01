"""Add immutable economic valuation for paint stock.

Revision ID: 7f4e9a1c2b3d
Revises: b2e4f6a8c0d2
"""

from alembic import op
import sqlalchemy as sa


revision = "7f4e9a1c2b3d"
down_revision = "b2e4f6a8c0d2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paint_movements", sa.Column("purchase_supplier", sa.String(160), nullable=True))
    op.add_column("paint_movements", sa.Column("purchase_invoice_number", sa.String(100), nullable=True))
    op.create_table(
        "paint_valuation_entries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reference_id", sa.Integer(), sa.ForeignKey("paint_references.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("movement_id", sa.Integer(), sa.ForeignKey("paint_movements.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("accredited_liters_delta", sa.Numeric(12, 3), nullable=False),
        sa.Column("estimated_liters_delta", sa.Numeric(12, 3), nullable=False),
        sa.Column("accredited_value_delta", sa.Numeric(16, 6), nullable=False),
        sa.Column("estimated_value_delta", sa.Numeric(16, 6), nullable=False),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('movement', 'opening', 'correction', 'reclassify')", name="ck_paint_valuation_kind"),
        sa.UniqueConstraint("movement_id", name="uq_paint_valuation_movement"),
        sa.UniqueConstraint("request_key", name="uq_paint_valuation_request_key"),
    )
    op.create_index("ix_paint_valuation_reference", "paint_valuation_entries", ["reference_id"])
    op.create_index("ix_paint_valuation_movement", "paint_valuation_entries", ["movement_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            CREATE TRIGGER paint_valuation_entries_immutable
            BEFORE UPDATE OR DELETE ON paint_valuation_entries
            FOR EACH ROW EXECUTE FUNCTION reject_paint_movement_mutation()
        """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER paint_valuation_entries_immutable ON paint_valuation_entries")
    op.drop_index("ix_paint_valuation_movement", table_name="paint_valuation_entries")
    op.drop_index("ix_paint_valuation_reference", table_name="paint_valuation_entries")
    op.drop_table("paint_valuation_entries")
    op.drop_column("paint_movements", "purchase_invoice_number")
    op.drop_column("paint_movements", "purchase_supplier")
