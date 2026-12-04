"""seed default plan catalogue (limits only; prices are set with `cloudguard plans-sync`)

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

PLANS = [
    # code, name, max_servers, max_members, log_quota_mb_per_day, is_trial, sort
    ("trial", "Trial", 5, 3, 1024, True, 0),
    ("starter", "Starter", 10, 5, 2048, False, 1),
    ("growth", "Growth", 50, 20, 10240, False, 2),
    ("agency", "Agency", 200, 50, 40960, False, 3),
    ("enterprise", "Enterprise", None, None, None, False, 4),
]


def upgrade() -> None:
    t = sa.table(
        "plans", sa.column("code"), sa.column("name"), sa.column("max_servers"), sa.column("max_members"),
        sa.column("log_quota_mb_per_day"), sa.column("is_trial"), sa.column("is_public"), sa.column("sort"),
        sa.column("currency"), sa.column("interval"),
    )
    op.bulk_insert(t, [
        dict(code=c, name=n, max_servers=s, max_members=m, log_quota_mb_per_day=q, is_trial=tr, is_public=True, sort=o, currency="USD", interval="month")
        for c, n, s, m, q, tr, o in PLANS
    ])


def downgrade() -> None:
    op.execute("DELETE FROM plans WHERE code IN ('trial','starter','growth','agency','enterprise')")
