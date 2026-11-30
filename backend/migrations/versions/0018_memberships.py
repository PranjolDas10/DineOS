"""memberships, invites, self-serve sign-up

Revision ID: 0018
Revises: 0017

A user is now one global identity (email + password) that can belong to several restaurants.
What used to be users.tenant_id + users.role moves to memberships (tenant_id, user_id, role),
which is tenant-scoped like every other table. Rows that point at "a user of this tenant"
(refresh tokens, devices) now reference the membership, so removing someone from a restaurant
cascades to their sessions and phones there and nowhere else.

The app role reads users only through a membership of the current tenant (RLS). The pre-tenant
steps (sign-up, invite accept, the restaurant list for the switcher) go through SECURITY DEFINER
functions, like login already does.
"""

from alembic import op

revision = "0018"
down_revision = "0017"

ROLES = "('owner', 'manager', 'staff')"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE tenants ADD COLUMN currency text NOT NULL DEFAULT 'USD'"
        " CHECK (currency ~ '^[A-Z]{3}$')"
    )
    op.execute(f"""
        CREATE TABLE memberships (
            tenant_id uuid NOT NULL DEFAULT current_tenant_id() REFERENCES tenants (id),
            user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            role text NOT NULL CHECK (role IN {ROLES}),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, user_id)
        )
    """)
    op.execute("CREATE INDEX memberships_user_idx ON memberships (user_id)")
    op.execute(
        "INSERT INTO memberships (tenant_id, user_id, role, created_at)"
        " SELECT tenant_id, id, role, created_at FROM users"
    )
    for table in ("refresh_tokens", "devices"):
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {table}_tenant_id_user_id_fkey")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {table}_membership_fkey"
            " FOREIGN KEY (tenant_id, user_id) REFERENCES memberships (tenant_id, user_id)"
            " ON DELETE CASCADE"
        )
    op.execute("DROP POLICY tenant_isolation ON users")
    op.execute("ALTER TABLE users DROP COLUMN tenant_id, DROP COLUMN role")
    # A user is visible only while they belong to the current tenant. INSERT is checked against
    # the same rule, so the app role can't create users directly: auth_create_user does it.
    op.execute("""
        CREATE POLICY member_of_tenant ON users USING (EXISTS (
            SELECT 1 FROM memberships m
            WHERE m.user_id = users.id AND m.tenant_id = current_tenant_id()
        ))
    """)
    # No FORCE on memberships and invites: the SECURITY DEFINER functions below read them as
    # the table owner, before any tenant is set (same as users and refresh_tokens in 0004).
    op.execute("ALTER TABLE memberships ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON memberships USING (tenant_id = current_tenant_id())"
    )

    # Only the hash of an invite token is stored, like refresh tokens.
    op.execute(f"""
        CREATE TABLE invites (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL DEFAULT current_tenant_id() REFERENCES tenants (id),
            email text NOT NULL,
            role text NOT NULL CHECK (role IN {ROLES}),
            token_hash bytea NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            accepted_at timestamptz,
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("ALTER TABLE invites ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON invites USING (tenant_id = current_tenant_id())")

    # Pre-tenant functions. SECURITY DEFINER + pinned search_path, as in 0004.
    op.execute("DROP FUNCTION auth_user_by_email(text)")
    op.execute("""
        CREATE FUNCTION auth_user_by_email(p_email text)
        RETURNS TABLE (id uuid, password_hash text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$ SELECT id, password_hash FROM users WHERE lower(email) = lower(p_email) $$
    """)
    # The switcher's list: every restaurant the user belongs to, oldest membership first.
    op.execute("""
        CREATE FUNCTION auth_memberships(p_user uuid)
        RETURNS TABLE (tenant_id uuid, role text, restaurant text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT m.tenant_id, m.role, t.name
            FROM memberships m JOIN tenants t ON t.id = m.tenant_id
            WHERE m.user_id = p_user ORDER BY m.created_at, m.tenant_id
        $$
    """)
    # Sign-up: the app role still can't INSERT into tenants or users; these two are the only
    # way, and each does exactly one insert. They run in the caller's transaction, so a failed
    # sign-up leaves neither row behind.
    op.execute("""
        CREATE FUNCTION auth_create_tenant(p_name text, p_timezone text, p_currency text)
        RETURNS uuid
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            INSERT INTO tenants (name, timezone, currency) VALUES (p_name, p_timezone, p_currency)
            RETURNING id
        $$
    """)
    op.execute("""
        CREATE FUNCTION auth_create_user(p_email text, p_hash text)
        RETURNS uuid
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$ INSERT INTO users (email, password_hash) VALUES (p_email, p_hash) RETURNING id $$
    """)
    op.execute("""
        CREATE FUNCTION auth_invite(p_hash bytea)
        RETURNS TABLE (id uuid, tenant_id uuid, email text, role text, restaurant text,
                       pending boolean)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT i.id, i.tenant_id, i.email, i.role, t.name,
                   i.accepted_at IS NULL AND i.revoked_at IS NULL AND i.expires_at > now()
            FROM invites i JOIN tenants t ON t.id = i.tenant_id WHERE i.token_hash = p_hash
        $$
    """)
    for fn in (
        "auth_user_by_email(text)",
        "auth_memberships(uuid)",
        "auth_create_tenant(text, text, text)",
        "auth_create_user(text, text)",
        "auth_invite(bytea)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO dineos_app")


def downgrade() -> None:
    # Lossy: a user in several restaurants keeps only their oldest membership.
    for fn in (
        "auth_invite(bytea)",
        "auth_create_user(text, text)",
        "auth_create_tenant(text, text, text)",
        "auth_memberships(uuid)",
        "auth_user_by_email(text)",
    ):
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("DROP TABLE invites")
    op.execute("DROP POLICY member_of_tenant ON users")
    op.execute("ALTER TABLE users ADD COLUMN tenant_id uuid REFERENCES tenants (id)")
    op.execute(
        "ALTER TABLE users ADD COLUMN role text NOT NULL DEFAULT 'owner'"
        " CHECK (role IN ('owner', 'staff'))"
    )
    op.execute("""
        UPDATE users u SET tenant_id = m.tenant_id,
            role = CASE WHEN m.role = 'owner' THEN 'owner' ELSE 'staff' END
        FROM (SELECT DISTINCT ON (user_id) * FROM memberships ORDER BY user_id, created_at) m
        WHERE m.user_id = u.id
    """)
    op.execute("DELETE FROM users WHERE tenant_id IS NULL")
    op.execute("ALTER TABLE users ALTER COLUMN tenant_id SET NOT NULL")
    op.execute("ALTER TABLE users ALTER COLUMN tenant_id SET DEFAULT current_tenant_id()")
    op.execute("ALTER TABLE users ADD CONSTRAINT users_tenant_id_id_key UNIQUE (tenant_id, id)")
    op.execute("CREATE POLICY tenant_isolation ON users USING (tenant_id = current_tenant_id())")
    for table in ("refresh_tokens", "devices"):
        op.execute(
            f"DELETE FROM {table} t WHERE NOT EXISTS (SELECT 1 FROM users u"
            " WHERE u.id = t.user_id AND u.tenant_id = t.tenant_id)"
        )
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {table}_membership_fkey")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {table}_tenant_id_user_id_fkey"
            " FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id) ON DELETE CASCADE"
        )
    op.execute("DROP TABLE memberships")
    op.execute("ALTER TABLE tenants DROP COLUMN currency")
    op.execute("""
        CREATE FUNCTION auth_user_by_email(p_email text)
        RETURNS TABLE (id uuid, tenant_id uuid, password_hash text, role text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT id, tenant_id, password_hash, role FROM users WHERE lower(email) = lower(p_email)
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION auth_user_by_email(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION auth_user_by_email(text) TO dineos_app")
