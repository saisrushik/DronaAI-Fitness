"""Phone calls to the coach by the voice agent, and safety concerns

Revision ID: b1d3f5a7c9e0
Revises: a9c1e3f5b7d8
Create Date: 2026-12-29 12:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b1d3f5a7c9e0'
down_revision: Union[str, None] = 'a9c1e3f5b7d8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The least-privilege app role (scripts/create_app_role.py) may not exist, e.g. in CI.
_APP_ROLE = 'fitness_app'


def upgrade() -> None:
    # Where the coach is phoned, and when they agreed to it.
    op.add_column('coaches', sa.Column('phone_number', sa.String(length=16), nullable=True))
    op.add_column('coaches', sa.Column('calls_agreed_at', sa.DateTime(timezone=True), nullable=True))
    # A coach's answer that was given on a call and written down from what they said.
    op.add_column(
        'customer_requests',
        sa.Column('answered_by_phone', sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    # One row for each call, or for the reason it was not placed. What was said is not stored.
    op.create_table(
        'coach_calls',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('request_id', sa.Uuid(), nullable=False),
        sa.Column('customer_id', sa.Uuid(), nullable=False),
        sa.Column('coach_id', sa.Uuid(), nullable=False),
        sa.Column('reason', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('outcome', sa.String(length=16), nullable=False),
        sa.Column('note', sa.String(length=200), nullable=False),
        sa.Column('attempt_id', sa.String(length=80), nullable=True),
        sa.Column('token_hash', sa.String(length=64), nullable=True),
        sa.Column('duration_seconds', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['coach_id'], ['coaches.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['request_id'], ['customer_requests.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_coach_calls_attempt_id'), 'coach_calls', ['attempt_id'], unique=False)
    op.create_index(op.f('ix_coach_calls_coach_id'), 'coach_calls', ['coach_id'], unique=False)
    op.create_index(op.f('ix_coach_calls_customer_id'), 'coach_calls', ['customer_id'], unique=False)
    op.create_index(op.f('ix_coach_calls_request_id'), 'coach_calls', ['request_id'], unique=False)
    # The app adds and updates calls. It never deletes one: they go with the request.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_APP_ROLE}') THEN
                GRANT SELECT, INSERT, UPDATE ON TABLE coach_calls TO {_APP_ROLE};
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_coach_calls_request_id'), table_name='coach_calls')
    op.drop_index(op.f('ix_coach_calls_customer_id'), table_name='coach_calls')
    op.drop_index(op.f('ix_coach_calls_coach_id'), table_name='coach_calls')
    op.drop_index(op.f('ix_coach_calls_attempt_id'), table_name='coach_calls')
    op.drop_table('coach_calls')
    op.drop_column('customer_requests', 'answered_by_phone')
    op.drop_column('coaches', 'calls_agreed_at')
    op.drop_column('coaches', 'phone_number')
