"""password resets, sign out everywhere, one pending invite per email

Revision ID: 0027
Revises: 0026

A reset token belongs to a user, not a restaurant (one password opens every restaurant the
person belongs to), so password_resets has no tenant_id. The app role has no grants on it at
all: the SECURITY DEFINER functions below are the only way in, and each does one thing.
Only the token's hash is stored, like invites and refresh tokens.

Invites: "a new invite replaces the pending one" was an UPDATE then an INSERT, so two managers
inviting the same person at once could leave two live links. A partial unique index makes it
one pending invite per email per restaurant, and the insert upserts into it.
"""

from alembic import op

revision = "0027"
down_revision = "0026"

_PATH = "SET search_path = pg_catalog, public, pg_temp"
_FUNCTIONS = (
    "auth_revoke_sessions(uuid)",
    "auth_set_password(uuid, text)",
    "auth_create_password_reset(uuid, bytea, interval, uuid)",
    "auth_reset_password(bytea, text)",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE password_resets (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            token_hash bytea NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            -- NULL: the person asked for it themselves. Otherwise the owner or manager who
            -- generated the link for them (kept for the audit trail).
            created_by uuid REFERENCES users (id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX password_resets_user_idx ON password_resets (user_id)")
    # Default privileges gave the app role read/write; take it back. RLS with no policy is a
    # second lock for any role that is not the owner.
    op.execute("REVOKE ALL ON password_resets FROM dineos_app")
    op.execute("ALTER TABLE password_resets ENABLE ROW LEVEL SECURITY")

    # Every refresh token of the user, in every restaurant: one person, one "sign out everywhere".
    op.execute(f"""
        CREATE FUNCTION auth_revoke_sessions(p_user uuid) RETURNS void
        LANGUAGE sql VOLATILE SECURITY DEFINER {_PATH}
        AS $$
            UPDATE refresh_tokens SET revoked_at = now()
            WHERE user_id = p_user AND revoked_at IS NULL
        $$
    """)
    op.execute(f"""
        CREATE FUNCTION auth_set_password(p_user uuid, p_hash text) RETURNS void
        LANGUAGE sql VOLATILE SECURITY DEFINER {_PATH}
        AS $$
            UPDATE users SET password_hash = p_hash WHERE id = p_user;
            SELECT auth_revoke_sessions(p_user);
        $$
    """)
    # A newer link replaces any older one still unused.
    op.execute(f"""
        CREATE FUNCTION auth_create_password_reset(
            p_user uuid, p_hash bytea, p_ttl interval, p_by uuid
        ) RETURNS timestamptz
        LANGUAGE sql VOLATILE SECURITY DEFINER {_PATH}
        AS $$
            UPDATE password_resets SET used_at = now() WHERE user_id = p_user AND used_at IS NULL;
            INSERT INTO password_resets (user_id, token_hash, expires_at, created_by)
            VALUES (p_user, p_hash, now() + p_ttl, p_by)
            RETURNING expires_at;
        $$
    """)
    # Claim the token (atomic: a second concurrent use matches nothing), set the password and
    # end every session. NULL = unknown, used or expired token.
    op.execute(f"""
        CREATE FUNCTION auth_reset_password(p_token bytea, p_hash text) RETURNS uuid
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER {_PATH}
        AS $$
        DECLARE v_user uuid;
        BEGIN
            UPDATE password_resets SET used_at = now()
            WHERE token_hash = p_token AND used_at IS NULL AND expires_at > now()
            RETURNING user_id INTO v_user;
            IF v_user IS NOT NULL THEN
                PERFORM auth_set_password(v_user, p_hash);
            END IF;
            RETURN v_user;
        END
        $$
    """)
    for fn in _FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO dineos_app")

    # Keep the newest of any duplicate pending invites, then forbid duplicates.
    op.execute("""
        UPDATE invites i SET revoked_at = now()
        WHERE accepted_at IS NULL AND revoked_at IS NULL AND EXISTS (
            SELECT 1 FROM invites j
            WHERE j.tenant_id = i.tenant_id AND lower(j.email) = lower(i.email)
              AND j.accepted_at IS NULL AND j.revoked_at IS NULL AND j.id > i.id
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX invites_one_pending ON invites (tenant_id, lower(email))"
        " WHERE accepted_at IS NULL AND revoked_at IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX invites_one_pending")
    for fn in reversed(_FUNCTIONS):
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("DROP TABLE password_resets")
