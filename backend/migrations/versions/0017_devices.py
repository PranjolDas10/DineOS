"""devices: FCM registration tokens for push alerts

Revision ID: 0017
Revises: 0016

One row per app install per restaurant. The phone re-registers its token on every sign-in and
app start (upsert on (tenant_id, token)), which refreshes last_seen_at. Sign-out deletes the row,
and so does FCM answering UNREGISTERED for the token.
"""

from alembic import op

revision = "0017"
down_revision = "0016"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE devices (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL DEFAULT current_tenant_id() REFERENCES tenants (id),
            user_id uuid NOT NULL,
            token text NOT NULL,
            platform text NOT NULL CHECK (platform IN ('android', 'ios', 'web')),
            created_at timestamptz NOT NULL DEFAULT now(),
            last_seen_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, token),
            FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE devices ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE devices FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON devices USING (tenant_id = current_tenant_id())")


def downgrade() -> None:
    op.execute("DROP TABLE devices")
