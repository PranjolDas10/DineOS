"""restaurant settings, idempotent sign-up, staff linked to members

Revision ID: 0028
Revises: 0027

- tenants: the app role may now UPDATE name, timezone, currency and version, and nothing else
  (column-level grant): id and created_at stay out of reach, RLS still limits it to its own row.
- auth_create_tenant takes the client's id. A retried or double-clicked sign-up sends the same id,
  so the second insert does nothing and the API answers with the restaurant the first one made.
- staff.user_id: the person on the schedule who signs in as this member. Composite FK to the
  membership, so it can only point at someone in the same restaurant; removing the member
  unlinks the staff row (the shifts and labor history stay).
"""

from alembic import op

revision = "0028"
down_revision = "0027"

_PATH = "SET search_path = pg_catalog, public, pg_temp"


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN version integer NOT NULL DEFAULT 1")
    op.execute("GRANT UPDATE (name, timezone, currency, version) ON tenants TO dineos_app")

    op.execute(f"""
        CREATE FUNCTION auth_create_tenant(
            p_id uuid, p_name text, p_timezone text, p_currency text
        ) RETURNS uuid
        LANGUAGE sql VOLATILE SECURITY DEFINER {_PATH}
        AS $$
            INSERT INTO tenants (id, name, timezone, currency)
            VALUES (coalesce(p_id, uuidv7()), p_name, p_timezone, p_currency)
            ON CONFLICT (id) DO NOTHING
            RETURNING id
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION auth_create_tenant(uuid, text, text, text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION auth_create_tenant(uuid, text, text, text) TO dineos_app")
    op.execute("DROP FUNCTION auth_create_tenant(text, text, text)")

    op.execute("ALTER TABLE staff ADD COLUMN user_id uuid")
    op.execute(
        "ALTER TABLE staff ADD CONSTRAINT staff_member_fkey FOREIGN KEY (tenant_id, user_id)"
        " REFERENCES memberships (tenant_id, user_id) ON DELETE SET NULL (user_id)"
    )
    op.execute("ALTER TABLE staff ADD CONSTRAINT staff_user_key UNIQUE (tenant_id, user_id)")


def downgrade() -> None:
    op.execute("ALTER TABLE staff DROP COLUMN user_id")
    op.execute(f"""
        CREATE FUNCTION auth_create_tenant(p_name text, p_timezone text, p_currency text)
        RETURNS uuid
        LANGUAGE sql VOLATILE SECURITY DEFINER {_PATH}
        AS $$
            INSERT INTO tenants (name, timezone, currency) VALUES (p_name, p_timezone, p_currency)
            RETURNING id
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION auth_create_tenant(text, text, text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION auth_create_tenant(text, text, text) TO dineos_app")
    op.execute("DROP FUNCTION auth_create_tenant(uuid, text, text, text)")
    op.execute("REVOKE UPDATE (name, timezone, currency, version) ON tenants FROM dineos_app")
    op.execute("ALTER TABLE tenants DROP COLUMN version")
