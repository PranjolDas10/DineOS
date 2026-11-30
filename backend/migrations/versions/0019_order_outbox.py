"""order outbox for the Celery relay, dedup by sequence, pickup + DoorDash integrations

Revision ID: 0019
Revises: 0018

order_outbox holds one row per order event that still has to reach the broker. It is written
in the same transaction as the event, so an event is published if and only if it committed.
The relay claims rows across tenants (SECURITY DEFINER, like claim_job), publishes them to
Celery, and deletes them in one transaction: a broker outage leaves them in place.

order_events loses its unique content hash: a change back to an earlier version (A -> B -> A)
is a real new version. Dedup is now "same content as the order's latest event", plus, for
sources that send one, the sender's sequence number (order_events.sequence).

Downgrade is lossy: it drops pickup/DoorDash connections, and re-adding the unique content
hash fails once an order has gone A -> B -> A (delete the older duplicate events first).
"""

from alembic import op

revision = "0019"
down_revision = "0018"

_STORE_FN = """
    CREATE FUNCTION integration_for_store(p_provider text, p_store_id text)
    RETURNS TABLE (tenant_id uuid, auto_accept boolean{extra})
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
        SELECT tenant_id, auto_accept{extra_col} FROM integrations
        WHERE provider = p_provider AND external_store_id = p_store_id
    $$
"""


def _replace_store_fn(extra: str, extra_col: str) -> None:
    op.execute("DROP FUNCTION integration_for_store(text, text)")
    op.execute(_STORE_FN.format(extra=extra, extra_col=extra_col))
    op.execute("REVOKE ALL ON FUNCTION integration_for_store(text, text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION integration_for_store(text, text) TO dineos_app")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE order_events"
        " DROP CONSTRAINT order_events_tenant_id_source_external_id_content_sha256_key"
    )
    op.execute("ALTER TABLE order_events ADD COLUMN sequence bigint")
    op.execute(
        "CREATE INDEX order_events_order_idx ON order_events (tenant_id, source, external_id, id)"
    )

    op.execute("""
        CREATE TABLE order_outbox (
            event_id uuid PRIMARY KEY REFERENCES order_events (id),
            tenant_id uuid NOT NULL DEFAULT current_tenant_id() REFERENCES tenants (id),
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("ALTER TABLE order_outbox ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE order_outbox FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON order_outbox USING (tenant_id = current_tenant_id())"
    )
    # Oldest first; rows another relay holds are skipped, and the lock lasts until the caller's
    # transaction ends, so a relay that dies mid-publish leaves its rows for the next one.
    op.execute("""
        CREATE FUNCTION claim_order_outbox(p_limit integer)
        RETURNS TABLE (event_id uuid, tenant_id uuid)
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT event_id, tenant_id FROM order_outbox
            ORDER BY event_id
            LIMIT p_limit
            FOR UPDATE SKIP LOCKED
        $$
    """)
    op.execute("""
        CREATE FUNCTION ack_order_outbox(p_ids uuid[])
        RETURNS void
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$ DELETE FROM order_outbox WHERE event_id = ANY (p_ids) $$
    """)
    for fn in ("claim_order_outbox(integer)", "ack_order_outbox(uuid[])"):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO dineos_app")

    # Pickup: the restaurant's own site/phone orders, signed with a per-restaurant secret.
    op.execute("ALTER TABLE integrations DROP CONSTRAINT integrations_provider_check")
    op.execute(
        "ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check"
        " CHECK (provider IN ('uber_eats', 'doordash', 'pickup'))"
    )
    op.execute("ALTER TABLE integrations ADD COLUMN secret text")
    _replace_store_fn(", secret text", ", secret")


def downgrade() -> None:
    _replace_store_fn("", "")
    op.execute("ALTER TABLE integrations DROP COLUMN secret")
    op.execute("DELETE FROM integrations WHERE provider <> 'uber_eats'")
    op.execute("ALTER TABLE integrations DROP CONSTRAINT integrations_provider_check")
    op.execute(
        "ALTER TABLE integrations ADD CONSTRAINT integrations_provider_check"
        " CHECK (provider IN ('uber_eats'))"
    )
    op.execute("DROP FUNCTION ack_order_outbox(uuid[])")
    op.execute("DROP FUNCTION claim_order_outbox(integer)")
    op.execute("DROP TABLE order_outbox")
    op.execute("DROP INDEX order_events_order_idx")
    op.execute("ALTER TABLE order_events DROP COLUMN sequence")
    op.execute(
        "ALTER TABLE order_events ADD UNIQUE (tenant_id, source, external_id, content_sha256)"
    )
