"""AI plan drafts: status, generator and generation details on plans

Revision ID: c5e7a9b1d3f4
Revises: b4d6f8a0c2e3
Create Date: 2026-12-25 23:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c5e7a9b1d3f4'
down_revision: Union[str, None] = 'b4d6f8a0c2e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing plans were all sent to the customer by the rule-based generator.
    op.add_column(
        'workout_diet_plans',
        sa.Column('status', sa.String(length=10), server_default='sent', nullable=False),
    )
    op.add_column(
        'workout_diet_plans',
        sa.Column('generator', sa.String(length=10), server_default='rules', nullable=False),
    )
    op.add_column(
        'workout_diet_plans',
        sa.Column('generation_meta', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        'workout_diet_plans',
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        op.f('ix_workout_diet_plans_status'), 'workout_diet_plans', ['status'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_workout_diet_plans_status'), table_name='workout_diet_plans')
    op.drop_column('workout_diet_plans', 'sent_at')
    op.drop_column('workout_diet_plans', 'generation_meta')
    op.drop_column('workout_diet_plans', 'generator')
    op.drop_column('workout_diet_plans', 'status')
