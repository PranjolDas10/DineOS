"""store claims: a delivery store routes orders only once its ownership is proven

Revision ID: 0024
Revises: 0023

Before this, any manager could type any Uber Eats or DoorDash store id and receive (and
auto-accept) that store's orders. Now a claim is `pending` until the platform proves the
restaurant controls the store: Uber through its OAuth sign-in (the merchant's token lists the
stores they can manage), DoorDash through an operator check until partner onboarding exists.

Only verified claims are unique per store and only they route webhooks, so a squatter's
pending claim can neither receive orders nor keep the real owner out. Pending claims expire.
Existing platform rows were never proven, so they become pending.
"""

from alembic import op

revision = "0024"
down_revision = "0023"

_STORE_FN = """
    CREATE FUNCTION integration_for_store(p_provider text, p_store_id text)
    RETURNS TABLE (tenant_id uuid, auto_accept boolean, secret text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
        SELECT tenant_id, auto_accept, secret FROM integrations
        WHERE provider = p_provider AND external_store_id = p_store_id{where}
    $$
"""


def _replace_store_fn(where: str) -> None:
    op.execute("DROP FUNCTION integration_for_store(text, text)")
    op.execute(_STORE_FN.format(where=where))
    op.execute("REVOKE ALL ON FUNCTION integration_for_store(text, text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION integration_for_store(text, text) TO dineos_app")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE integrations"
        " ADD COLUMN status text NOT NULL DEFAULT 'verified'"
        " CHECK (status IN ('pending', 'verified')),"
        " ADD COLUMN expires_at timestamptz,"
        " ADD CONSTRAINT integrations_pending_expires"
        " CHECK ((status = 'pending') = (expires_at IS NOT NULL))"
    )
    op.execute(
        "UPDATE integrations SET status = 'pending', expires_at = now() + interval '3 days'"
        " WHERE provider IN ('uber_eats', 'doordash')"
    )
    op.execute(
        "ALTER TABLE integrations DROP CONSTRAINT integrations_provider_external_store_id_key"
    )
    # One verified owner per store across all tenants; pending claims never block anyone.
    op.execute(
        "CREATE UNIQUE INDEX integrations_verified_store ON integrations"
        " (provider, external_store_id) WHERE status = 'verified'"
    )
    op.execute(
        "CREATE UNIQUE INDEX integrations_tenant_store ON integrations"
        " (tenant_id, provider, external_store_id)"
    )
    _replace_store_fn(" AND status = 'verified'")


def downgrade() -> None:
    _replace_store_fn("")
    op.execute("DROP INDEX integrations_tenant_store")
    op.execute("DROP INDEX integrations_verified_store")
    op.execute("DELETE FROM integrations WHERE status = 'pending'")
    op.execute(
        "ALTER TABLE integrations ADD CONSTRAINT integrations_provider_external_store_id_key"
        " UNIQUE (provider, external_store_id)"
    )
    op.execute(
        "ALTER TABLE integrations DROP CONSTRAINT integrations_pending_expires,"
        " DROP COLUMN expires_at, DROP COLUMN status"
    )
