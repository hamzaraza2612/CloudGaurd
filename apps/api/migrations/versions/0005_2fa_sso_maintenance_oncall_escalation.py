"""2fa sso maintenance oncall escalation

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-06 13:44:55.285213
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('escalation_policies',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('steps', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('repeat', sa.Integer(), nullable=False),
    sa.Column('min_severity', sa.String(length=16), nullable=False),
    sa.Column('is_default', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_escalation_policies_organization_id'), 'escalation_policies', ['organization_id'], unique=False)
    op.create_table('oncall_schedules',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('timezone', sa.String(length=64), nullable=False),
    sa.Column('rotation', sa.String(length=16), nullable=False),
    sa.Column('handoff_time', sa.String(length=5), nullable=False),
    sa.Column('handoff_weekday', sa.Integer(), nullable=False),
    sa.Column('anchor_date', sa.Date(), nullable=False),
    sa.Column('participants', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('overrides', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_oncall_schedules_organization_id'), 'oncall_schedules', ['organization_id'], unique=False)
    op.create_table('maintenance_windows',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('organization_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.Column('server_id', sa.UUID(), nullable=True),
    sa.Column('monitor_id', sa.UUID(), nullable=True),
    sa.Column('service', sa.String(length=120), nullable=True),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['monitor_id'], ['monitors.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['server_id'], ['servers.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_maintenance_windows_organization_id'), 'maintenance_windows', ['organization_id'], unique=False)
    op.add_column('alert_rules', sa.Column('escalation_policy_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_alert_rules_escalation_policy', 'alert_rules', 'escalation_policies', ['escalation_policy_id'], ['id'], ondelete='SET NULL')
    op.add_column('alerts', sa.Column('snoozed_until', sa.DateTime(timezone=True), nullable=True))
    op.add_column('alerts', sa.Column('suppressed', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('alerts', sa.Column('escalation_policy_id', sa.UUID(), nullable=True))
    op.add_column('alerts', sa.Column('escalation_step', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('alerts', sa.Column('escalation_round', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('alerts', sa.Column('next_escalation_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f('ix_alerts_next_escalation_at'), 'alerts', ['next_escalation_at'], unique=False)
    op.create_foreign_key('fk_alerts_escalation_policy', 'alerts', 'escalation_policies', ['escalation_policy_id'], ['id'], ondelete='SET NULL')
    op.add_column('organizations', sa.Column('require_2fa', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('organizations', sa.Column('sso_config_encrypted', sa.Text(), nullable=True))
    op.add_column('organizations', sa.Column('sso_enabled', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('organizations', sa.Column('sso_enforced', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('sessions', sa.Column('auth_method', sa.String(length=16), nullable=False, server_default='password'))
    op.add_column('users', sa.Column('phone', sa.String(length=32), nullable=True))
    op.add_column('users', sa.Column('totp_secret_encrypted', sa.Text(), nullable=True))
    op.add_column('users', sa.Column('totp_enabled_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('totp_last_counter', sa.BigInteger(), nullable=True))
    op.add_column('users', sa.Column('recovery_codes', postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column('sessions', 'auth_method')
    op.drop_column('users', 'recovery_codes')
    op.drop_column('users', 'totp_last_counter')
    op.drop_column('users', 'totp_enabled_at')
    op.drop_column('users', 'totp_secret_encrypted')
    op.drop_column('users', 'phone')
    op.drop_column('organizations', 'sso_enforced')
    op.drop_column('organizations', 'sso_enabled')
    op.drop_column('organizations', 'sso_config_encrypted')
    op.drop_column('organizations', 'require_2fa')
    op.drop_constraint('fk_alerts_escalation_policy', 'alerts', type_='foreignkey')
    op.drop_index(op.f('ix_alerts_next_escalation_at'), table_name='alerts')
    op.drop_column('alerts', 'next_escalation_at')
    op.drop_column('alerts', 'escalation_round')
    op.drop_column('alerts', 'escalation_step')
    op.drop_column('alerts', 'escalation_policy_id')
    op.drop_column('alerts', 'suppressed')
    op.drop_column('alerts', 'snoozed_until')
    op.drop_constraint('fk_alert_rules_escalation_policy', 'alert_rules', type_='foreignkey')
    op.drop_column('alert_rules', 'escalation_policy_id')
    op.drop_index(op.f('ix_maintenance_windows_organization_id'), table_name='maintenance_windows')
    op.drop_table('maintenance_windows')
    op.drop_index(op.f('ix_oncall_schedules_organization_id'), table_name='oncall_schedules')
    op.drop_table('oncall_schedules')
    op.drop_index(op.f('ix_escalation_policies_organization_id'), table_name='escalation_policies')
    op.drop_table('escalation_policies')
