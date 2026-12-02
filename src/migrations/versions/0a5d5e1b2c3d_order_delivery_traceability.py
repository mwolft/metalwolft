"""Persist checkout delivery snapshot and immutable order estimate.

Revision ID: 0a5d5e1b2c3d
Revises: f1d2e3a4b5c6
"""
from alembic import op
import sqlalchemy as sa


revision = '0a5d5e1b2c3d'
down_revision = 'f1d2e3a4b5c6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('checkout_sessions', sa.Column('delivery_estimate_snapshot', sa.JSON(), nullable=True))
    op.add_column('orders', sa.Column('original_delivery_start_at', sa.Date(), nullable=True))
    op.add_column('orders', sa.Column('original_delivery_end_at', sa.Date(), nullable=True))
    op.add_column('orders', sa.Column('automatic_delivery_at', sa.Date(), nullable=True))
    op.create_table(
        'order_delivery_date_change',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('order_id', sa.Integer(), sa.ForeignKey('orders.id'), nullable=False),
        sa.Column('previous_date', sa.Date(), nullable=True),
        sa.Column('new_date', sa.Date(), nullable=True),
        sa.Column('changed_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('reason', sa.String(255), nullable=True),
        sa.Column('source', sa.String(40), nullable=False),
        sa.Column('actor', sa.String(255), nullable=True),
    )
    op.create_index('ix_order_delivery_date_change_order_id', 'order_delivery_date_change', ['order_id'])


def downgrade():
    op.drop_index('ix_order_delivery_date_change_order_id', table_name='order_delivery_date_change')
    op.drop_table('order_delivery_date_change')
    op.drop_column('orders', 'automatic_delivery_at')
    op.drop_column('orders', 'original_delivery_end_at')
    op.drop_column('orders', 'original_delivery_start_at')
    op.drop_column('checkout_sessions', 'delivery_estimate_snapshot')
