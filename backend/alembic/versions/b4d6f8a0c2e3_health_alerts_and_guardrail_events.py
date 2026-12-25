"""health alert notifications and guardrail audit log

Revision ID: b4d6f8a0c2e3
Revises: a3c5e7f9b1d2
Create Date: 2026-12-25 16:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b4d6f8a0c2e3'
down_revision: Union[str, None] = 'a3c5e7f9b1d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('notifications', sa.Column('customer_id', sa.UUID(), nullable=True))
    op.add_column('notifications', sa.Column('kind', sa.String(length=20), server_default='general', nullable=False))
    op.alter_column(
        'notifications', 'message',
        type_=sa.String(length=600),
        existing_type=sa.String(length=300),
        existing_nullable=False,
    )
    op.create_foreign_key(
        'notifications_customer_id_fkey', 'notifications', 'customers',
        ['customer_id'], ['id'], ondelete='CASCADE',
    )
    op.create_index(op.f('ix_notifications_customer_id'), 'notifications', ['customer_id'], unique=False)

    op.create_table(
        'guardrail_events',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('customer_id', sa.UUID(), nullable=False),
        sa.Column('plan_id', sa.UUID(), nullable=True),
        sa.Column('source', sa.String(length=20), nullable=False),
        sa.Column('rule', sa.String(length=40), nullable=False),
        sa.Column('action', sa.String(length=10), nullable=False),
        sa.Column('detail', sa.String(length=1000), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['plan_id'], ['workout_diet_plans.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_guardrail_events_customer_id'), 'guardrail_events', ['customer_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_guardrail_events_customer_id'), table_name='guardrail_events')
    op.drop_table('guardrail_events')

    op.drop_index(op.f('ix_notifications_customer_id'), table_name='notifications')
    op.drop_constraint('notifications_customer_id_fkey', 'notifications', type_='foreignkey')
    op.execute('UPDATE notifications SET message = left(message, 300)')
    op.alter_column(
        'notifications', 'message',
        type_=sa.String(length=300),
        existing_type=sa.String(length=600),
        existing_nullable=False,
    )
    op.drop_column('notifications', 'kind')
    op.drop_column('notifications', 'customer_id')
