"""checklist check events remember who ticked them

Revision ID: 0021
Revises: 0020

Plain uuid, no foreign key: users are global, a removed member's history stays, and the name is
looked up through the tenant's membership (RLS) when a run is shown. Old rows stay NULL.
"""

from alembic import op

revision = "0021"
down_revision = "0020"


def upgrade() -> None:
    op.execute("ALTER TABLE checklist_checks ADD COLUMN checked_by uuid")


def downgrade() -> None:
    op.execute("ALTER TABLE checklist_checks DROP COLUMN checked_by")
