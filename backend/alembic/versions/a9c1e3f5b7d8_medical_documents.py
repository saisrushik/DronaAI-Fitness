"""Medical history: analyses of the medical documents a customer uploads

Revision ID: a9c1e3f5b7d8
Revises: f8b0d2e4a6c7
Create Date: 2026-12-28 16:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a9c1e3f5b7d8'
down_revision: Union[str, None] = 'f8b0d2e4a6c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The least-privilege app role (scripts/create_app_role.py) may not exist, e.g. in CI.
_APP_ROLE = 'fitness_app'


def upgrade() -> None:
    # The uploaded file and its text are not stored: only what was worked out from them.
    op.create_table(
        'medical_documents',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('customer_id', sa.Uuid(), nullable=False),
        sa.Column('file_name', sa.String(length=80), nullable=False),
        sa.Column('file_type', sa.String(length=10), nullable=False),
        sa.Column('size_bytes', sa.Integer(), nullable=False),
        sa.Column('pages', sa.Integer(), nullable=True),
        sa.Column('source', sa.String(length=10), nullable=False),
        sa.Column('analysis', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_medical_documents_customer_id'), 'medical_documents', ['customer_id'], unique=False
    )
    # A customer may delete a document from their medical history, so the app role may
    # delete rows of this table. It may not delete from the other tables.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_APP_ROLE}') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE medical_documents TO {_APP_ROLE};
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_medical_documents_customer_id'), table_name='medical_documents')
    op.drop_table('medical_documents')
