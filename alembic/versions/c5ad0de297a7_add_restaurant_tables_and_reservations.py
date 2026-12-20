"""add restaurant tables and reservations

Revision ID: c5ad0de297a7
Revises: 38d22c744d42
Create Date: 2026-12-20 19:21:14.541838

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c5ad0de297a7'
down_revision: Union[str, Sequence[str], None] = '38d22c744d42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('restaurant_tables',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('label', sa.String(length=32), nullable=False),
        sa.Column('capacity', sa.Integer(), nullable=False),
        sa.CheckConstraint('capacity BETWEEN 1 AND 8', name='ck_table_capacity'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('label')
    )
    op.create_table('reservations',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('table_id', sa.Uuid(), nullable=True),
        sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('party_size', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("(status = 'confirmed') = (table_id IS NOT NULL)", name='ck_table_assignment'),
        sa.CheckConstraint("""
CASE EXTRACT(ISODOW FROM starts_at AT TIME ZONE INTERVAL '+05:30')
    WHEN 1 THEN FALSE
    WHEN 6 THEN (starts_at AT TIME ZONE INTERVAL '+05:30')::time IN
        ('11:00','12:30','14:00','15:30','17:00','18:30','20:00')
    WHEN 7 THEN (starts_at AT TIME ZONE INTERVAL '+05:30')::time IN
        ('11:00','12:30','14:00','15:30','17:00','18:30')
    ELSE (starts_at AT TIME ZONE INTERVAL '+05:30')::time IN
        ('12:00','13:30','15:00','16:30','18:00','19:30')
END
""", name="ck_reservation_slot"),
        sa.CheckConstraint("status IN ('pending','confirmed','cancelled')", name='ck_reservation_status'),
        sa.CheckConstraint('party_size BETWEEN 1 AND 8', name='ck_reservation_party'),
        sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ),
        sa.ForeignKeyConstraint(['table_id'], ['restaurant_tables.id'], ),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_reservations_conversation_created', 'reservations', ['conversation_id', 'created_at'], unique=False)
    op.create_index('uq_confirmed_table_slot', 'reservations', ['table_id', 'starts_at'], unique=True, postgresql_where=sa.text("status = 'confirmed'"))
    op.create_index('uq_live_conversation_slot', 'reservations', ['conversation_id', 'starts_at'], unique=True, postgresql_where=sa.text("status <> 'cancelled'"))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_live_conversation_slot', table_name='reservations', postgresql_where=sa.text("status <> 'cancelled'"))
    op.drop_index('uq_confirmed_table_slot', table_name='reservations', postgresql_where=sa.text("status = 'confirmed'"))
    op.drop_index('ix_reservations_conversation_created', table_name='reservations')
    op.drop_table('reservations')
    op.drop_table('restaurant_tables')
