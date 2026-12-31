"""Add paint work sessions and links to immutable inventory movements.

Revision ID: b2e4f6a8c0d2
Revises: c7e8f901a2b3
"""

from alembic import op
import sqlalchemy as sa


revision = "b2e4f6a8c0d2"
down_revision = "c7e8f901a2b3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paint_work_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("treatment", sa.String(12), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("note", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("corrected_session_id", sa.Integer(), sa.ForeignKey("paint_work_sessions.id"), nullable=True),
        sa.CheckConstraint("treatment IN ('primer', 'enamel')", name="ck_paint_work_session_treatment"),
        sa.CheckConstraint("kind IN ('work', 'correction')", name="ck_paint_work_session_kind"),
        sa.CheckConstraint("(kind = 'work' AND corrected_session_id IS NULL) OR (kind = 'correction' AND corrected_session_id IS NOT NULL)", name="ck_paint_work_session_correction_consistency"),
        sa.UniqueConstraint("request_key", name="uq_paint_work_session_request_key"),
    )
    op.create_table(
        "paint_work_session_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("paint_work_sessions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("order_detail_id", sa.Integer(), sa.ForeignKey("order_details.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("units_delta", sa.Integer(), nullable=False),
        sa.UniqueConstraint("session_id", "order_detail_id", name="uq_paint_session_line_detail"),
        sa.CheckConstraint("units_delta <> 0", name="ck_paint_session_line_units_nonzero"),
    )
    op.create_index("ix_paint_session_lines_detail", "paint_work_session_lines", ["order_detail_id"])
    op.create_table(
        "paint_work_session_movements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("paint_work_sessions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("movement_id", sa.Integer(), sa.ForeignKey("paint_movements.id", ondelete="RESTRICT"), nullable=False),
        sa.UniqueConstraint("movement_id", name="uq_paint_session_movement_once"),
    )
    op.create_index("ix_paint_session_movements_session", "paint_work_session_movements", ["session_id"])
    op.execute("""
        CREATE FUNCTION prevent_paint_work_history_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'Paint work history is immutable; record a correction instead';
        END;
        $$ LANGUAGE plpgsql
    """)
    for table in ("paint_work_sessions", "paint_work_session_lines", "paint_work_session_movements"):
        op.execute(f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION prevent_paint_work_history_mutation()")


def downgrade():
    op.drop_index("ix_paint_session_movements_session", table_name="paint_work_session_movements")
    op.drop_table("paint_work_session_movements")
    op.drop_index("ix_paint_session_lines_detail", table_name="paint_work_session_lines")
    op.drop_table("paint_work_session_lines")
    op.drop_table("paint_work_sessions")
    op.execute("DROP FUNCTION IF EXISTS prevent_paint_work_history_mutation()")
