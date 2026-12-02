"""first-run checklist dismissal, versioned channel fees

Revision ID: 0029
Revises: 0028

Onboarding progress is derived from the data on every read; the only thing stored is that the
owner closed the checklist card. channel_fees.version numbers each fee change, so the job that
reposts past sales at the new fee has an idempotency key per change.
"""

from alembic import op

revision = "0029"
down_revision = "0028"


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN onboarding_dismissed_at timestamptz")
    op.execute("GRANT UPDATE (onboarding_dismissed_at) ON tenants TO dineos_app")
    op.execute("ALTER TABLE channel_fees ADD COLUMN version integer NOT NULL DEFAULT 1")


def downgrade() -> None:
    op.execute("ALTER TABLE channel_fees DROP COLUMN version")
    op.execute("REVOKE UPDATE (onboarding_dismissed_at) ON tenants FROM dineos_app")
    op.execute("ALTER TABLE tenants DROP COLUMN onboarding_dismissed_at")
