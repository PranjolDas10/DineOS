"""customers: people identified by an order channel, derived from order events

Revision ID: 0023
Revises: 0022

A customer exists only where a channel gives a stable identity (a pickup phone number, a
platform's customer id). Dine-in and platforms without one stay anonymous: orders.customer_id
is null. Rows are derived by the order projection, so a replay rebuilds them.

Minimal personal data, by design: a display name (first name and last initial), the last four
digits of a phone for display, and key_hash, an HMAC (server-side key) of the phone or platform
id. No raw phone, no address, no email. The same fields (and nothing more) sit in the
order_events payload, which is append-only; see decisions.md for the retention note.
"""

from alembic import op

revision = "0023"
down_revision = "0022"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE customers (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL DEFAULT current_tenant_id() REFERENCES tenants (id),
            key_hash bytea NOT NULL CHECK (octet_length(key_hash) = 32),
            name text,
            phone_last4 text CHECK (phone_last4 ~ '^[0-9]{4}$'),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, key_hash),
            UNIQUE (tenant_id, id)
        )
    """)
    op.execute("ALTER TABLE customers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customers FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON customers USING (tenant_id = current_tenant_id())"
    )
    # MATCH SIMPLE: a null customer_id (anonymous order) is not checked.
    op.execute("""
        ALTER TABLE orders
            ADD COLUMN customer_id uuid,
            ADD FOREIGN KEY (tenant_id, customer_id) REFERENCES customers (tenant_id, id)
    """)
    op.execute(
        "CREATE INDEX orders_customer_idx ON orders (tenant_id, customer_id, placed_at)"
        " WHERE customer_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX orders_customer_idx")
    op.execute("ALTER TABLE orders DROP COLUMN customer_id")
    op.execute("DROP TABLE customers")
