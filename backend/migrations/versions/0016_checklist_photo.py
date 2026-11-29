"""checklist photo proof: an optional photo on a check event

Revision ID: 0016
Revises: 0015

The photo attaches to the check event (client-generated id), not to the item, so an offline
phone can sync the check first and the photo whenever its upload finishes.
"""

from alembic import op

revision = "0016"
down_revision = "0015"


def upgrade() -> None:
    op.execute("ALTER TABLE checklist_checks ADD COLUMN photo_key text")


def downgrade() -> None:
    op.execute("ALTER TABLE checklist_checks DROP COLUMN photo_key")
