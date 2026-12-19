"""Add paint references, commercial color links and immutable stock movements.

Revision ID: d8e9f0a1b2c3
Revises: 0a5d5e1b2c3d
"""

from alembic import op
import sqlalchemy as sa


revision = "d8e9f0a1b2c3"
down_revision = "0a5d5e1b2c3d"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paint_references",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("brand_range", sa.String(120), nullable=False),
        sa.Column("color_name", sa.String(120), nullable=False),
        sa.Column("ral_code", sa.String(30)),
        sa.Column("finish", sa.String(80), nullable=False),
        sa.Column("texture", sa.String(80), nullable=False),
        sa.Column("paint_type", sa.String(80), nullable=False),
        sa.Column("category", sa.String(80), nullable=False),
        sa.Column("purchase_format_liters", sa.Numeric(12, 3), nullable=False),
        sa.Column("minimum_stock_liters", sa.Numeric(12, 3), nullable=False),
        sa.Column("supplier", sa.String(160)),
        sa.Column("notes", sa.Text()),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.CheckConstraint("purchase_format_liters > 0", name="ck_paint_reference_format_positive"),
        sa.CheckConstraint("minimum_stock_liters >= 0", name="ck_paint_reference_minimum_nonnegative"),
    )
    op.create_table(
        "paint_color_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reference_id", sa.Integer(), sa.ForeignKey("paint_references.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("commercial_color_code", sa.String(50), nullable=False),
        sa.UniqueConstraint("reference_id", "commercial_color_code", name="uq_paint_color_link_reference_code"),
    )
    op.create_index("ix_paint_color_links_code", "paint_color_links", ["commercial_color_code"])
    op.create_table(
        "paint_movements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("reference_id", sa.Integer(), sa.ForeignKey("paint_references.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("movement_type", sa.String(24), nullable=False),
        sa.Column("quantity_liters", sa.Numeric(12, 3), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("acquisition_cost", sa.Numeric(12, 2)),
        sa.CheckConstraint("quantity_liters <> 0", name="ck_paint_movement_nonzero"),
        sa.CheckConstraint(
            "(movement_type IN ('initial', 'purchase') AND quantity_liters > 0) OR "
            "(movement_type IN ('consumption', 'loss') AND quantity_liters < 0) OR "
            "(movement_type = 'adjustment' AND quantity_liters <> 0)",
            name="ck_paint_movement_direction",
        ),
        sa.CheckConstraint("acquisition_cost IS NULL OR acquisition_cost >= 0", name="ck_paint_movement_cost_nonnegative"),
    )
    op.create_index("ix_paint_movements_reference_id", "paint_movements", ["reference_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            CREATE FUNCTION check_paint_movement_balance() RETURNS trigger AS $$
            DECLARE current_balance numeric(12, 3);
            BEGIN
                PERFORM 1 FROM paint_references WHERE id = NEW.reference_id FOR UPDATE;
                SELECT COALESCE(SUM(quantity_liters), 0) INTO current_balance
                FROM paint_movements WHERE reference_id = NEW.reference_id;
                IF current_balance + NEW.quantity_liters < 0 THEN
                    RAISE EXCEPTION 'Paint stock cannot become negative';
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
        """)
        op.execute("""
            CREATE TRIGGER paint_movements_nonnegative
            BEFORE INSERT ON paint_movements
            FOR EACH ROW EXECUTE FUNCTION check_paint_movement_balance()
        """)
        op.execute("""
            CREATE FUNCTION reject_paint_movement_mutation() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'Paint movements are immutable';
            END;
            $$ LANGUAGE plpgsql
        """)
        op.execute("""
            CREATE TRIGGER paint_movements_immutable
            BEFORE UPDATE OR DELETE ON paint_movements
            FOR EACH ROW EXECUTE FUNCTION reject_paint_movement_mutation()
        """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER paint_movements_nonnegative ON paint_movements")
        op.execute("DROP FUNCTION check_paint_movement_balance()")
        op.execute("DROP TRIGGER paint_movements_immutable ON paint_movements")
        op.execute("DROP FUNCTION reject_paint_movement_mutation()")
    op.drop_index("ix_paint_movements_reference_id", table_name="paint_movements")
    op.drop_table("paint_movements")
    op.drop_index("ix_paint_color_links_code", table_name="paint_color_links")
    op.drop_table("paint_color_links")
    op.drop_table("paint_references")
