"""Chat: answer language per session, and the assistant's answer on a request it raised

Revision ID: f8b0d2e4a6c7
Revises: e7a9c1d3f5b6
Create Date: 2026-12-27 19:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f8b0d2e4a6c7'
down_revision: Union[str, None] = 'e7a9c1d3f5b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Empty means English, so existing conversations carry on as they were.
    op.add_column('sessions', sa.Column('language', sa.String(length=10), nullable=True), schema='chat')
    # Only requests the chat assistant raises have one; every existing request stays as it is.
    op.add_column('customer_requests', sa.Column('ai_answer', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('customer_requests', 'ai_answer')
    op.drop_column('sessions', 'language', schema='chat')
