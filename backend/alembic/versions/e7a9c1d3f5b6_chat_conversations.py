"""Chat assistant: conversations in their own schema

Revision ID: e7a9c1d3f5b6
Revises: d6f8b0c2e4a5
Create Date: 2026-12-27 17:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'e7a9c1d3f5b6'
down_revision: Union[str, None] = 'd6f8b0c2e4a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SCHEMA = 'chat'
# The least-privilege app role (scripts/create_app_role.py) may not exist, e.g. in CI.
_APP_ROLE = 'fitness_app'


def _app_role_grant(statement: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_APP_ROLE}') THEN
                {statement};
            END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    op.execute(f'CREATE SCHEMA IF NOT EXISTS {_SCHEMA}')
    op.create_table(
        'sessions',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('title', sa.String(length=80), nullable=False),
        sa.Column('focus_id', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        schema=_SCHEMA,
    )
    op.create_index('ix_chat_sessions_user_id', 'sessions', ['user_id'], schema=_SCHEMA)
    op.create_table(
        'messages',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('session_id', sa.Uuid(), nullable=False),
        sa.Column('role', sa.String(length=10), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('meta', postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['session_id'], [f'{_SCHEMA}.sessions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        schema=_SCHEMA,
    )
    op.create_index('ix_chat_messages_session_id', 'messages', ['session_id'], schema=_SCHEMA)

    # The app reads and writes conversations. It may delete a conversation the user asks to
    # delete; the messages go with it through the foreign key.
    _app_role_grant(f'GRANT USAGE ON SCHEMA {_SCHEMA} TO {_APP_ROLE}')
    _app_role_grant(f'GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA {_SCHEMA} TO {_APP_ROLE}')
    _app_role_grant(f'GRANT DELETE ON TABLE {_SCHEMA}.sessions TO {_APP_ROLE}')


def downgrade() -> None:
    op.drop_index('ix_chat_messages_session_id', table_name='messages', schema=_SCHEMA)
    op.drop_table('messages', schema=_SCHEMA)
    op.drop_index('ix_chat_sessions_user_id', table_name='sessions', schema=_SCHEMA)
    op.drop_table('sessions', schema=_SCHEMA)
    op.execute(f'DROP SCHEMA IF EXISTS {_SCHEMA}')