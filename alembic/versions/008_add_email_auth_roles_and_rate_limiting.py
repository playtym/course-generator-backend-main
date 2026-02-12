"""add_email_auth_roles_and_rate_limiting

Revision ID: 008_email_auth
Revises: 007_add_status
Create Date: 2025-12-03

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

# revision identifiers, used by Alembic.
revision = '008_email_auth'
down_revision = '007_add_status'
branch_labels = None
depends_on = None


def upgrade():
    # 1. Add new columns to users table
    op.add_column('users', sa.Column('email_verified', sa.Boolean(), nullable=False, server_default='false'))
    op.add_column('users', sa.Column('role', sa.String(20), nullable=False, server_default='consumer'))
    op.add_column('users', sa.Column('auth_providers', ARRAY(sa.String()), nullable=False, server_default='{}'))

    # 2. Migrate existing users data
    op.execute("UPDATE users SET auth_providers = ARRAY[auth_provider]::varchar[] WHERE auth_provider IS NOT NULL")
    op.execute("UPDATE users SET email_verified = true WHERE auth_provider = 'google'")

    # 3. Drop old auth_provider column
    op.drop_column('users', 'auth_provider')

    # 4. Create email_verification_tokens table
    op.create_table(
        'email_verification_tokens',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('email', sa.String(255), nullable=False),
        sa.Column('token', sa.String(255), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('used_at', sa.DateTime(), nullable=True),
        sa.Column('ip_address', sa.String(45), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_email', 'email_verification_tokens', ['email'])
    op.create_index('idx_token', 'email_verification_tokens', ['token'], unique=True)
    op.create_index('idx_email_token_expiry', 'email_verification_tokens', ['email', 'expires_at'])

    # 5. Create magic_link_rate_limit table
    op.create_table(
        'magic_link_rate_limit',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('email', sa.String(255), nullable=False),
        sa.Column('request_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('window_start', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_email_window', 'magic_link_rate_limit', ['email', 'window_start'])


def downgrade():
    # Drop new tables
    op.drop_table('magic_link_rate_limit')
    op.drop_table('email_verification_tokens')

    # Restore old auth_provider column
    op.add_column('users', sa.Column('auth_provider', sa.String(50), nullable=True))
    op.execute("UPDATE users SET auth_provider = auth_providers[1] WHERE array_length(auth_providers, 1) > 0")
    op.alter_column('users', 'auth_provider', nullable=False)

    # Drop new columns
    op.drop_column('users', 'auth_providers')
    op.drop_column('users', 'role')
    op.drop_column('users', 'email_verified')
