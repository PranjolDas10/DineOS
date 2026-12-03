"""Seed a demo restaurant with fake data, for the web dashboard and the public demo.

    uv run python -m app.seed            # demo@dineos.dev / DINEOS_PASSWORD (default below)
    docker compose run --rm migrate python -m app.seed

Everything here is invented sample data, never real restaurant numbers. Dates are relative to
today, so the demo shows the last four weeks as of the day it was seeded. Refuses to run twice
for the same email unless --reset is given, which deletes the demo restaurant first (the public
demo reseeds nightly so its "last 7 days" never goes empty).
"""

import asyncio
import os
import random
import sys
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app import jobs, storage
from app.alerts import service as alerts
from app.auth.cli import create_owner
from app.auth.service import hash_password
from app.auth.tokens import issue_access
from app.checklists import service as checklists
from app.checklists.models import Check, Run
from app.config import MigrationSettings, settings
from app.db import SessionLocal, set_tenant
from app.inventory import service as inventory
from app.ledger import service as _ledger  # noqa: F401  (registers the post_order job)
from app.main import app
from app.orders import service as orders

EMAIL = "demo@dineos.dev"
STAFF_EMAIL = "staff@dineos.dev"
TZ = "America/New_York"
DAYS = 28

# name: (base_unit, pack_qty, pack_price_cents)
INGREDIENTS = {
    "Chicken thigh": ("g", 10000, 10560),
    "Lamb shoulder": ("g", 5000, 14080),
    "Paneer": ("g", 2000, 4180),
    "Onion": ("g", 22680, 5720),
    "Tomatoes": ("g", 11340, 2400),
    "Tomato puree": ("g", 3000, 1140),
    "Butter": ("g", 1000, 2090),
    "Cream": ("ml", 1000, 1360),
    "Yogurt": ("ml", 3780, 1720),
    "Ginger-garlic paste": ("g", 1000, 1540),
    "Garam masala": ("g", 500, 2530),
    "Chickpeas": ("g", 2500, 900),
    "Spinach": ("g", 2500, 1980),
    "Flour": ("g", 22680, 4180),
    "Basmati rice": ("g", 9072, 4620),
    "Mango pulp": ("ml", 850, 990),
}
# Supplier prices that moved since: name -> (days ago, new pack_price_cents). The menu costs
# page shows what each did to the dishes that use it.
PRICE_MOVES = {
    "Lamb shoulder": (16, 15490),  # +10%
    "Paneer": (11, 4520),  # +8%
    "Butter": (8, 2490),  # +19%
    "Chicken thigh": (5, 11400),  # +8%
    "Onion": (3, 5150),  # -10%
}
# name: (par level, reorder point, on hand now), in the base unit. Counted at par a week ago;
# "now" is a count taken as the seed runs, so a few items read low or out (Tomatoes, as on
# the product cover) and raise low-stock alerts.
# Thrown away: (ingredient, qty in base unit, reason, note, days ago).
WASTE = [
    ("Paneer", 600, "expired", None, 5),
    ("Chicken thigh", 1200, "dropped", None, 4),
    ("Tomatoes", 900, "spoiled", None, 2),
    ("Basmati rice", 1500, "overcooked", None, 1),
    ("Onion", 400, "other", "Prep over-cut for a cancelled party", 1),
]
STOCK = {
    "Chicken thigh": (20000, 8000, 14500),
    "Lamb shoulder": (10000, 4000, 6200),
    "Paneer": (8000, 3000, 2400),
    "Onion": (25000, 10000, 18000),
    "Tomatoes": (12000, 4000, 1800),
    "Tomato puree": (9000, 3000, 5200),
    "Butter": (4000, 1500, 2600),
    "Cream": (6000, 2000, 3100),
    "Yogurt": (7560, 3000, 4200),
    "Ginger-garlic paste": (3000, 1000, 1900),
    "Garam masala": (1000, 300, 620),
    "Chickpeas": (5000, 2000, 3600),
    "Spinach": (5000, 2000, 2800),
    "Flour": (22680, 8000, 15400),
    "Basmati rice": (18144, 6000, 11200),
    "Mango pulp": (3400, 850, 0),
}
# Who each ingredient is ordered from (its default supplier and the supplier on its prices).
SUPPLIERS = {
    ("Metro Meat & Dairy", "555-0142", "Dana Whitfield", "orders@metro-meat.example"): [
        "Chicken thigh",
        "Lamb shoulder",
        "Paneer",
        "Butter",
        "Cream",
        "Yogurt",
    ],
    ("Green Valley Produce", "555-0187", "Luis Ortega", None): ["Onion", "Tomatoes", "Spinach"],
    ("Spice Bazaar Wholesale", None, None, "sales@spice-bazaar.example"): [
        "Tomato puree",
        "Ginger-garlic paste",
        "Garam masala",
        "Chickpeas",
        "Flour",
        "Basmati rice",
        "Mango pulp",
    ],
}
# name: (yield_qty, yield_unit, [(ingredient or sub-recipe, qty)]); sub-recipes come first
RECIPES: dict[str, tuple[int, str, list[tuple[str, int]]]] = {
    "Onion masala": (
        1000,
        "g",
        [
            ("Onion", 1200),
            ("Tomatoes", 300),
            ("Ginger-garlic paste", 100),
            ("Tomato puree", 400),
            ("Garam masala", 20),
        ],
    ),
    "Makhani gravy": (
        5000,
        "g",
        [("Onion masala", 1000), ("Tomato puree", 3000), ("Butter", 250), ("Cream", 500)],
    ),
    "Butter chicken": (1, "each", [("Chicken thigh", 240), ("Makhani gravy", 260), ("Cream", 30)]),
    "Paneer makhani": (1, "each", [("Paneer", 200), ("Makhani gravy", 260), ("Butter", 15)]),
    "Rogan josh": (1, "each", [("Lamb shoulder", 260), ("Onion masala", 150), ("Yogurt", 80)]),
    "Chana masala": (1, "each", [("Chickpeas", 220), ("Onion masala", 140), ("Tomato puree", 80)]),
    "Saag paneer": (1, "each", [("Spinach", 300), ("Paneer", 150), ("Onion masala", 60)]),
    "Garlic naan": (1, "each", [("Flour", 110), ("Butter", 12), ("Ginger-garlic paste", 6)]),
    "Steamed rice": (1, "each", [("Basmati rice", 120)]),
}
# name: (price_cents, recipe or None)
MENU: dict[str, tuple[int, str | None]] = {
    "Butter Chicken": (1799, "Butter chicken"),
    "Paneer Makhani": (1599, "Paneer makhani"),
    "Lamb Rogan Josh": (2199, "Rogan josh"),
    "Chana Masala": (1399, "Chana masala"),
    "Saag Paneer": (1599, "Saag paneer"),
    "Garlic Naan": (399, "Garlic naan"),
    "Basmati Rice": (349, "Steamed rice"),
    "Mango Lassi": (549, None),  # no recipe yet: the dashboard shows its cost as unknown
}
CLOSING_ITEMS = [
    "Fryer off, oil filtered",
    "Tandoor off and covered",
    "Walk-in door shut, temperature logged",
    "Gravies cooled, labeled and dated",
    "Prep surfaces sanitized",
    "Floors swept and mopped",
    "Trash and recycling out",
    "Till counted, cash in the safe",
    "Back door locked, alarm set",
]

# Weighted mains/sides; "Chef's Special" is not on the menu, so it stays unmapped.
MAINS = ["Butter Chicken"] * 5 + ["Paneer Makhani"] * 3 + ["Lamb Rogan Josh"] * 2
MAINS += ["Chana Masala"] * 2 + ["Saag Paneer"] * 2 + ["Chef's Special"]
SIDES = ["Garlic Naan"] * 4 + ["Basmati Rice"] * 2 + ["Mango Lassi"]
# channel: (orders per weekday, commission bps)
CHANNELS = {"dine_in": (26, 0), "ubereats": (11, 3000), "doordash": (8, 2500), "pickup": (6, 0)}
# Regulars. Pickup orders carry a phone (the restaurant's own site knows it), DoorDash orders a
# platform customer id; dine-in and Uber Eats orders stay anonymous, as in real data. People
# early in the list order often and the long tail once or twice (weights below), so the repeat
# rate lands near what a neighbourhood restaurant sees. 555-010x numbers are fiction.
FIRST = [
    "Aarav",
    "Priya",
    "Mateo",
    "Sofia",
    "Jonah",
    "Leila",
    "Dev",
    "Hannah",
    "Omar",
    "Chloe",
    "Ravi",
    "Mei",
    "Noah",
    "Ananya",
    "Luca",
    "Zoe",
    "Imran",
    "Elena",
    "Kabir",
    "Grace",
    "Tomas",
    "Isha",
    "Ben",
    "Amara",
    "Yusuf",
    "Nina",
    "Arjun",
    "Camila",
    "Felix",
    "Sana",
    "Owen",
    "Tara",
    "Hugo",
    "Lena",
    "Vikram",
    "Maya",
]
LAST = ["Mehta", "Nair", "Alvarez", "Rossi", "Kim", "Haddad", "Patel"]
PEOPLE = [
    f"{FIRST[i % len(FIRST)]} {LAST[i % len(LAST)]}" for i in range(220)
]  # 36 and 7: no repeats
# name: (hourly_rate_cents, role on their shifts, local (start, end) per day)
STAFF = {
    "Ravi": (2400, "head cook", ("10:30", "21:30")),
    "Meena": (2000, "line cook", ("16:00", "22:00")),
    "Arjun": (1600, "server", ("11:00", "15:00")),
    "Priya": (1600, "server", ("16:30", "22:00")),
    "Sam": (1500, "dish", ("17:00", "22:00")),
}
# Where each ingredient lives; anything not listed is "other".
STORAGE = {
    "walk_in": ["Chicken thigh", "Lamb shoulder", "Paneer", "Butter", "Cream", "Yogurt", "Spinach"],
    "dry": ["Onion", "Tomatoes", "Chickpeas", "Flour", "Basmati rice", "Garam masala"],
    "bar": ["Mango pulp"],
}


async def _delete_tenant(conn: AsyncConnection, tenant_id: uuid.UUID) -> None:
    """Delete one tenant and all its rows, as the owner role. Tables are found by their
    tenant_id column and deleted in passes: a table whose rows are still referenced fails its
    foreign key, rolls back to a savepoint and is retried after its children are gone, so there
    is no hand-kept deletion order to forget when a table is added."""
    tables = list(
        await conn.scalars(
            text(
                "SELECT table_name FROM information_schema.columns"
                " WHERE table_schema = 'public' AND column_name = 'tenant_id'"
            )
        )
    )
    while tables:
        blocked = []
        for table in tables:
            try:
                async with conn.begin_nested():
                    await conn.execute(
                        text(f'DELETE FROM "{table}" WHERE tenant_id = :t'), {"t": tenant_id}
                    )
            except IntegrityError:
                blocked.append(table)
        if len(blocked) == len(tables):
            raise RuntimeError(f"Can't delete tenant rows from: {', '.join(blocked)}")
        tables = blocked
    await conn.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})


async def seed(password: str, reset: bool = False) -> None:
    if not settings.dev_mode and os.environ.get("DEMO_MODE") != "1":
        # A production server must never get the demo owner (whose password is public).
        raise SystemExit(
            "Demo data only goes into development (DEV_MODE=1) or the public demo"
            " (DEMO_MODE=1, infra/compose.demo.yml)."
        )
    rng = random.Random(7)  # same demo every run
    tz = ZoneInfo(TZ)
    today = datetime.now(tz).date()
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.begin() as conn:
        existing = set(
            await conn.scalars(
                text(
                    "SELECT m.tenant_id FROM memberships m JOIN users u ON u.id = m.user_id"
                    " WHERE lower(u.email) = ANY(:e)"
                ),
                {"e": [EMAIL, STAFF_EMAIL]},
            )
        )
        if existing and not reset:
            raise SystemExit(f"{EMAIL} already exists; pass --reset to reseed the demo.")
        for tenant_id in existing:
            await _delete_tenant(conn, tenant_id)
        await conn.execute(
            text("DELETE FROM users WHERE lower(email) = ANY(:e)"), {"e": [EMAIL, STAFF_EMAIL]}
        )
    tenant = await create_owner("Spice Route Kitchen (demo)", EMAIL, password, TZ)
    # A second, newly opened location: the restaurant switcher has somewhere to go.
    second = await create_owner("Spice Route Downtown (demo)", EMAIL, password, TZ)
    async with owner.begin() as conn:
        # The API checks the caller is still a member, so the seed acts as the real owner.
        owner_id = await conn.scalar(
            text("SELECT id FROM users WHERE lower(email) = lower(:e)"), {"e": EMAIL}
        )
        # A staff login for the role-aware views: checklists, stock, waste, scanning; no money.
        staff_id = await conn.scalar(
            text("INSERT INTO users (email, password_hash) VALUES (:e, :h) RETURNING id"),
            {"e": STAFF_EMAIL, "h": hash_password(password)},
        )
        await conn.execute(
            text("INSERT INTO memberships (tenant_id, user_id, role) VALUES (:t, :u, 'staff')"),
            {"t": tenant, "u": staff_id},
        )
        # The demo restaurant is set up already: no first-run list in the 30-second tour.
        await conn.execute(
            text("UPDATE tenants SET onboarding_dismissed_at = now() WHERE id = :t"), {"t": tenant}
        )
    await owner.dispose()
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, second)
        await checklists.create_default_template(session)

    headers = {"Authorization": f"Bearer {issue_access(owner_id, tenant, 'owner')}"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://seed", headers=headers
    ) as api:

        async def call(method: str, url: str, body: Any, **h: str) -> Any:
            # The seed goes through the real API, so the per-tenant rate limit applies to it
            # too. On a fast machine it outruns the bucket: wait as told, then carry on.
            while True:
                resp = await api.request(method, url, json=body, headers=h)
                if resp.status_code != 429:
                    break
                # The server says how long; there is no local event to wait on instead.
                await asyncio.sleep(int(resp.headers["Retry-After"]))
            resp.raise_for_status()
            return resp.json()

        supplier_of: dict[str, str] = {}
        for (supplier, phone, contact, email), names in SUPPLIERS.items():
            row = await call(
                "POST",
                "/v1/suppliers",
                {"name": supplier, "phone": phone, "contact_name": contact, "email": email},
            )
            supplier_of |= dict.fromkeys(names, row["id"])
        ids: dict[str, str] = {}
        for name, (unit, qty, cents) in INGREDIENTS.items():
            par, reorder, _ = STOCK[name]
            body = {
                "name": name,
                "base_unit": unit,
                "par_level": par,
                "reorder_point": reorder,
                "default_supplier_id": supplier_of[name],
                "storage_area": next((a for a, names in STORAGE.items() if name in names), "other"),
            }
            ids[name] = (await call("POST", "/v1/ingredients", body))["id"]
            prices = f"/v1/ingredients/{ids[name]}/prices"
            # The starting price predates the demo window; some then move inside it.
            pack = {"pack_qty": qty, "supplier_id": supplier_of[name]}
            await call(
                "POST",
                prices,
                {**pack, "pack_price_cents": cents, "observed_at": _days_ago(DAYS + 14)},
            )
            if name in PRICE_MOVES:
                ago, moved = PRICE_MOVES[name]
                await call(
                    "POST",
                    prices,
                    {**pack, "pack_price_cents": moved, "observed_at": _days_ago(ago)},
                )
        for name, (yqty, yunit, lines) in RECIPES.items():
            recipe = await call(
                "POST", "/v1/recipes", {"name": name, "yield_qty": yqty, "yield_unit": yunit}
            )
            await call(
                "PUT",
                f"/v1/recipes/{recipe['id']}/lines",
                {
                    "lines": [
                        {
                            "sub_recipe_id" if n in RECIPES else "ingredient_id": ids[n],
                            "qty": str(q),
                        }
                        for n, q in lines
                    ]
                },
                **{"If-Match": '"1"'},
            )
            ids[name] = recipe["id"]
        for name, (price, recipe_name) in MENU.items():
            await call(
                "POST",
                "/v1/menu-items",
                {"name": name, "price_cents": price, "recipe_id": recipe_name and ids[recipe_name]},
            )
        for channel, (_, bps) in CHANNELS.items():
            await call("PUT", f"/v1/channel-fees/{channel}", {"commission_bps": bps})
        await call(
            "POST",
            "/v1/checklists/templates",
            {
                "name": "Closing checklist",
                "days_of_week": list(range(7)),
                "due_minutes": 23 * 60,
                "items": [{"label": label} for label in CLOSING_ITEMS],
            },
        )
        for name, (rate, role, (start, end)) in STAFF.items():
            body = {"name": name, "hourly_rate_cents": rate}
            if name == "Meena":  # the staff login is Meena, so "my shifts" has shifts to show
                body["user_id"] = str(staff_id)
            staff = await call("POST", "/v1/staff", body)
            # Past four weeks plus the week ahead, so the schedule page has a full grid.
            for d in range(-7, DAYS):
                day = today - timedelta(days=d)
                await call(
                    "POST",
                    "/v1/shifts",
                    {
                        "staff_id": staff["id"],
                        "starts_at": _at(day, start, tz),
                        "ends_at": _at(day, end, tz),
                        "role": role,
                    },
                )

    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        n = 0
        crng = random.Random(13)  # its own stream: who ordered never shifts the order data
        weights = [1 / (i + 1) ** 0.7 for i in range(len(PEOPLE))]
        for d in range(DAYS):
            day = today - timedelta(days=d)
            busy = 1.4 if day.weekday() >= 4 else 1.0  # Friday-Sunday
            for channel, (per_day, _) in CHANNELS.items():
                for i in range(round(per_day * busy * rng.uniform(0.8, 1.2))):
                    n += 1
                    payload = _order(rng, n, channel, day, tz)
                    if channel in ("pickup", "doordash"):
                        who = crng.choices(range(len(PEOPLE)), weights)[0]
                        payload["customer"] = (
                            orders.phone_customer(f"+1 555 010 {who:04d}", PEOPLE[who])
                            if channel == "pickup"
                            else orders.platform_customer(channel, f"dd-cust-{who}", PEOPLE[who])
                        )
                    if d == 0 and channel == "ubereats" and i == 0:  # a cancel today, for the demo
                        payload["status"] = "cancelled"
                    await orders.ingest(session, "dineos", payload, None)
        await orders.project_pending(session)  # in-process: the seed runs without a broker
    while await jobs.run_once(["post_order", "order_stock"]) is not None:
        pass
    await _seed_stock(tenant, today, tz)
    await _seed_receipts(tenant, today)
    await _seed_checklists(tenant, today, tz)
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        # What confirming a receipt writes when a price moved (see receipts/review.py).
        for name, pct in (("Butter", 19), ("Chicken thigh", 8)):
            await alerts.notify(
                session,
                "price_change",
                f"{name} is up {pct}%",
                "From the Restaurant Depot receipt you just checked."
                " Menu costs shows which dishes it changes.",
            )
    print(f"Seeded {n} orders over {DAYS} days and {len(RECEIPTS)} receipts. Log in as {EMAIL}.")


# Days ago -> how the closing checklist went: on time, late, or never finished (items done).
CHECKLIST_DAYS = {1: "on_time", 2: "on_time", 3: "late", 4: "on_time", 5: "missed:8", 6: "on_time",
                  7: "late", 8: "on_time", 9: "on_time", 10: "missed:4"}  # fmt: skip


async def _seed_checklists(tenant: uuid.UUID, today: date, tz: ZoneInfo) -> None:
    """Ten past closings (on time, late, missed) with who ticked what, a few photo proofs, and
    tonight's run half done, so the Checklists page has history and live progress to show."""
    rng = random.Random(11)
    now = datetime.now(tz)
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        people = list(await session.scalars(text("SELECT user_id FROM memberships ORDER BY role")))
        for ago in (*CHECKLIST_DAYS, 0):
            day = today - timedelta(days=ago)
            await checklists.materialize(session, day)
            run = await session.scalar(select(Run).where(Run.business_date == day))
            assert run is not None
            outcome = CHECKLIST_DAYS.get(ago, "tonight")
            n = len(run.items) if not outcome.startswith("missed") else int(outcome.split(":")[1])
            if outcome == "tonight":
                n, finish = 5, now - timedelta(minutes=4)
            elif outcome == "late":
                finish = run.due_at + timedelta(minutes=rng.randint(20, 50))
            else:
                finish = run.due_at - timedelta(minutes=rng.randint(10, 40))
            for i, item in enumerate(run.items[:n]):
                photo = None
                if i == 2 and ago % 2 == 0:  # the walk-in temperature, as proof
                    photo = f"{tenant}/demo-check-{uuid.uuid4()}.svg"
                    svg = _proof_svg(item["label"], day)
                    await asyncio.to_thread(storage.put_bytes, photo, svg, "image/svg+xml")
                session.add(
                    Check(
                        id=uuid.uuid4(),
                        run_id=run.id,
                        item_id=uuid.UUID(item["id"]),
                        checked=True,
                        checked_at=finish - timedelta(minutes=(n - 1 - i) * 4),
                        checked_by=people[(i + ago) % len(people)],
                        photo_key=photo,
                    )
                )
            if ago > 0:
                run.alerted_at = now  # past runs: no overdue alert for a demo's history
                run.completed_at = finish if n == len(run.items) else None


def _proof_svg(label: str, day: date) -> bytes:
    """A plain drawn card standing in for a phone photo of a closing task."""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="320">'
        '<rect width="480" height="320" fill="#e8e6df"/>'
        '<rect x="40" y="40" width="400" height="240" rx="12" fill="#f4f3ee"'
        ' stroke="#b9b6aa" stroke-width="3"/>'
        '<g font-family="Arial, sans-serif" fill="#2b2b2b">'
        '<text x="64" y="110" font-size="22" font-weight="700">38 F</text>'
        f'<text x="64" y="150" font-size="16">{escape(label)}</text>'
        f'<text x="64" y="180" font-size="14" fill="#6b6a62">{day:%b %d, %Y}</text></g></svg>'
    ).encode()


async def _seed_stock(tenant: uuid.UUID, today: date, tz: ZoneInfo) -> None:
    """Counts after the sales are in, so each count's delta reads like a real correction."""
    week_ago = datetime.combine(today - timedelta(days=7), time(10), tz)
    just_now = datetime.now(tz) - timedelta(minutes=1)
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        ids = {n: i for i, (n, _) in (await inventory.ingredient_labels(session)).items()}
        for when, pick in ((week_ago, 0), (just_now, 2)):
            await inventory.record_counts(
                session,
                [
                    {
                        "id": await session.scalar(text("SELECT uuidv7()")),  # time-ordered
                        "ingredient_id": ids[name],
                        "counted_qty": Decimal(levels[pick]),
                        "counted_at": when,
                    }
                    for name, levels in STOCK.items()
                ],
            )
        # Waste from the last few days, before today's count (which already saw it).
        await inventory.record_waste(
            session,
            str(tenant),
            [
                {
                    "id": await session.scalar(text("SELECT uuidv7()")),
                    "ingredient_id": ids[name],
                    "quantity": Decimal(qty),
                    "reason": reason,
                    "note": note,
                    "occurred_at": datetime.combine(today - timedelta(days=days), time(22), tz),
                }
                for name, qty, reason, note, days in WASTE
            ],
        )
    while await jobs.run_once(["check_stock", "post_waste"]) is not None:
        pass


# Parsed receipts waiting for review, as if the model had read them: (description, qty, unit,
# total_cents, confidence). Low confidence = "check this" in the review screen.
RECEIPTS: dict[str, tuple[int, int | None, list[tuple[str, str, str, int, str]]]] = {
    # supplier: (days ago, total the model read or None, lines)
    "Restaurant Depot": (
        1,
        None,
        [
            ("Chicken thigh boneless", "40", "lb", 21120, "0.97"),
            ("Onion yellow jumbo", "50", "lb", 5720, "0.95"),
            ("Heavy cream 36%", "4", "l", 5440, "0.92"),
            ("PANR BLK 5LB", "2", "each", 9500, "0.61"),
            ("GHEE 1.6KG", "3", "each", 5397, "0.54"),
            ("Trash bags 42 gal", "1", "case", 2499, "0.93"),
        ],
    ),
    "Patel Brothers": (
        3,
        6150,  # the model read $61.50; the lines add up to $59.50, so the screen flags it
        [
            ("Garam masala", "1", "kg", 4800, "0.96"),
            ("Basmati rice", "20", "lb", 4130, "0.68"),
            ("Ginger garlic pste", "2", "kg", 3080, "0.72"),
        ],
    ),
}


async def _seed_receipts(tenant: uuid.UUID, today: date) -> None:
    await asyncio.to_thread(storage.ensure_bucket)  # idempotent; local runs skip storage-init
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        for supplier, (ago, read_total, lines) in RECEIPTS.items():
            key = f"{tenant}/receipts/demo-{uuid.uuid4()}.svg"
            total = read_total if read_total is not None else sum(line[3] for line in lines)
            day = today - timedelta(days=ago)
            await asyncio.to_thread(
                storage.put_bytes, key, _receipt_svg(supplier, day, lines, total), "image/svg+xml"
            )
            receipt_id = await session.scalar(
                text(
                    "INSERT INTO receipts (object_key, status, supplier_name, receipt_date,"
                    " total_cents, model, prompt_version, input_tokens, output_tokens)"
                    " VALUES (:k, 'parsed', :s, :d, :t, 'claude-haiku-5-5', 'demo', NULL, NULL)"
                    " RETURNING id"
                ),
                {"k": key, "s": supplier, "d": day, "t": total},
            )
            for position, (desc, qty, unit, cents, conf) in enumerate(lines):
                await session.execute(
                    text(
                        "INSERT INTO receipt_lines (receipt_id, position, description, quantity,"
                        " unit, line_total_cents, confidence)"
                        " VALUES (:r, :p, :d, :q, :u, :c, :conf)"
                    ),
                    {
                        "r": receipt_id,
                        "p": position,
                        "d": desc,
                        "q": Decimal(qty),
                        "u": unit,
                        "c": cents,
                        "conf": Decimal(conf),
                    },
                )


def _receipt_svg(
    supplier: str, day: date, lines: list[tuple[str, str, str, int, str]], total: int
) -> bytes:
    """A plain drawn receipt, so the demo has a photo to show next to the fields."""
    rows = [supplier.upper(), day.strftime("%m/%d/%Y"), ""]
    rows += [f"{d[:22].upper():<22} {q:>3} {u:<4} {c / 100:>8.2f}" for d, q, u, c, _ in lines]
    rows += ["", f"{'TOTAL':<31} {total / 100:>8.2f}", "", "THANK YOU"]
    text_rows = "".join(
        f'<text x="24" y="{48 + i * 26}">{escape(row)}</text>' for i, row in enumerate(rows)
    )
    height = 72 + len(rows) * 26
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="460" height="{height}">'
        f'<rect width="460" height="{height}" fill="#fbfaf6"/>'
        f'<g font-family="Courier New, monospace" font-size="15" fill="#2b2b2b"'
        f' style="white-space:pre">{text_rows}</g></svg>'
    ).encode()


def _days_ago(days: int) -> str:
    return (datetime.now(ZoneInfo("UTC")) - timedelta(days=days)).isoformat()


def _at(day: date, hhmm: str, tz: ZoneInfo) -> str:
    return datetime.combine(day, time.fromisoformat(hhmm), tz).isoformat()


def _order(rng: random.Random, n: int, channel: str, day: date, tz: ZoneInfo) -> dict[str, Any]:
    lines: dict[str, int] = {}
    for name in rng.choices(MAINS, k=rng.choice([1, 1, 2, 2, 3])) + rng.choices(
        SIDES, k=rng.randint(0, 3)
    ):
        lines[name] = lines.get(name, 0) + 1
    price = {name: MENU.get(name, (1899, None))[0] for name in lines}
    subtotal = sum(price[name] * q for name, q in lines.items())
    minute = rng.randint(11 * 60 + 30, 21 * 60 + 30)
    placed = datetime.combine(day, time(minute // 60, minute % 60), tz)
    tip = round(subtotal * rng.choice([0.15, 0.18, 0.2])) if channel == "dine_in" else 0
    return {
        "external_id": f"D{n:05d}",
        "channel": channel,
        "placed_at": placed.isoformat(),
        "tax_cents": round(subtotal * 0.08875),  # NYC sales tax
        "tip_cents": tip,
        "items": [
            {
                "name": name,
                "quantity": str(q),
                "unit_price_cents": price[name],
                "line_total_cents": price[name] * q,
            }
            for name, q in lines.items()
        ],
    }


if __name__ == "__main__":
    asyncio.run(
        seed(os.environ.get("DINEOS_PASSWORD", "demo-password-123"), reset="--reset" in sys.argv)
    )
