import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app import ratelimit
from app.auth.tokens import issue_access
from app.config import MigrationSettings
from app.db import engine
from app.main import app

MakeTenant = Callable[[], Awaitable[UUID]]


ROLES = ("owner", "manager", "staff")


def role_user(tenant_id: UUID, role: str) -> UUID:
    """The user make_tenant gives every tenant for each role (a stable id, so auth_headers
    stays a plain function)."""
    return uuid.uuid5(tenant_id, role)


def auth_headers(tenant_id: UUID, role: str = "owner") -> dict[str, str]:
    """Bearer header for one of make_tenant's members. The API checks the membership on every
    request, so a tenant that make_tenant did not create gets 401."""
    return {"Authorization": f"Bearer {issue_access(role_user(tenant_id, role), tenant_id, role)}"}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def _dispose_pool() -> AsyncIterator[None]:
    """Each test runs on a new event loop; pooled asyncpg connections are bound to the old one.
    Requested by the DB fixtures below (not autouse, so pure sync tests need no event loop)."""
    yield
    await engine.dispose()
    await ratelimit.client.aclose()  # same reason: its connections belong to this loop


@pytest.fixture
async def client(_dispose_pool: None) -> AsyncIterator[AsyncClient]:
    # Every test starts with full buckets (all test requests share one client IP).
    async for key in ratelimit.client.scan_iter("rl:*"):
        await ratelimit.client.delete(key)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
async def created_tenants(_dispose_pool: None) -> AsyncIterator[list[UUID]]:
    """Tenants to delete after the test, with all their rows. make_tenant adds to it; a test
    that creates tenants through the API (sign-up) appends their ids itself."""
    created: list[UUID] = []
    yield created
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.begin() as conn:
        # Children before parents (FK order).
        for table in (
            "devices",
            "stock_alerts",
            "stock_movements",
            "webhook_deliveries",
            "integrations",
            "ledger_daily",
            "ledger_entries",
            "ledger_transactions",
            "channel_fees",
            "order_items",
            "orders",
            "customers",
            "order_outbox",
            "order_events",
            "sales_imports",
            "jobs",
            "alerts",
            "checklist_checks",
            "checklist_runs",
            "checklist_templates",
            "shifts",
            "staff",
            "extraction_cache",
            "receipt_labels",
            "receipt_lines",
            "receipts",
            "menu_items",
            "recipe_lines",
            "recipes",
            "ingredient_prices",
            "ingredients",
            "suppliers",
            "refresh_tokens",
            "invites",
            "memberships",
        ):
            await conn.execute(
                text(f"DELETE FROM {table} WHERE tenant_id = ANY(:ids)"), {"ids": created}
            )
        await conn.execute(text("DELETE FROM tenants WHERE id = ANY(:ids)"), {"ids": created})
        # Users are global: drop the ones no restaurant has any more.
        await conn.execute(
            text(
                "DELETE FROM users u WHERE NOT EXISTS"
                " (SELECT 1 FROM memberships m WHERE m.user_id = u.id)"
            )
        )
    await owner.dispose()


@pytest.fixture
async def make_tenant(created_tenants: list[UUID]) -> MakeTenant:
    """Create tenants as the owner role (the app role can't); deleted after the test."""
    owner = create_async_engine(MigrationSettings().migration_database_url)

    async def make() -> UUID:
        tenant_id = uuid.uuid4()
        async with owner.begin() as conn:
            await conn.execute(
                text("INSERT INTO tenants (id, name) VALUES (:id, 'test')"), {"id": tenant_id}
            )
            for role in ROLES:
                user_id = role_user(tenant_id, role)
                await conn.execute(
                    text("INSERT INTO users (id, email, password_hash) VALUES (:u, :e, 'x')"),
                    {"u": user_id, "e": f"{role}-{tenant_id}@test.invalid"},
                )
                await conn.execute(
                    text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, :r)"),
                    {"t": tenant_id, "u": user_id, "r": role},
                )
        created_tenants.append(tenant_id)
        return tenant_id

    return make


async def add_user(
    tenant_id: UUID, email: str, password_hash: str = "x", role: str = "owner"
) -> UUID:
    """A user with a membership in tenant_id (as the owner role, like the CLI). An existing
    email gets the membership added."""
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.begin() as conn:
        user_id: UUID = await conn.scalar(
            text("SELECT id FROM users WHERE lower(email) = lower(:e)"), {"e": email}
        ) or await conn.scalar(
            text("INSERT INTO users (email, password_hash) VALUES (:e, :h) RETURNING id"),
            {"e": email, "h": password_hash},
        )
        await conn.execute(
            text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, :r)"),
            {"t": tenant_id, "u": user_id, "r": role},
        )
    await owner.dispose()
    return user_id


async def member_headers(tenant_id: UUID, role: str) -> dict[str, str]:
    """Bearer header for a new member of a tenant that make_tenant did not create (sign-up)."""
    user_id = await add_user(tenant_id, f"{role}-{uuid.uuid4().hex[:8]}@test.invalid", role=role)
    return {"Authorization": f"Bearer {issue_access(user_id, tenant_id, role)}"}
