# DineOS

**An operations and profit platform for independent restaurants.** It answers the question an owner has at the end of the week: *after food, delivery commissions and labor, what did I keep, and what should I change?* Used daily by 3 restaurants.

Multi-tenant by row-level security, double-entry books, idempotent order ingestion from several channels, and a human-in-the-loop receipt pipeline that reads supplier invoices with Claude vision. A FastAPI backend, a Next.js dashboard, and an offline-first Android app ([DineOS-android](https://github.com/PranjolDas10/DineOS-android)).

![Profit page: what was left after food, commissions and labor, with a per-day trend](design/screenshots/profit-light.png)

> Every number and name in the screenshots is seeded demo data (a fictional restaurant), not real figures.

## Contents

- [What is built](#what-is-built)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [How the data flows](#how-the-data-flows)
- [Engineering decisions worth reading](#engineering-decisions-worth-reading)
- [Metrics](#metrics)
- [Run it locally](#run-it-locally)
- [Tests and quality gates](#tests-and-quality-gates)
- [Repository layout](#repository-layout)
- [Deploying](#deploying)

## What is built

Everything below exists in the code and is covered by the API routers or web pages named in the right column.

| Area | What it does | Where |
|---|---|---|
| **Profit by channel and dish** | Every sale posts to a double-entry ledger. The dashboard shows what dine-in and each delivery app left after food cost, platform commission, waste and labor, per day, channel and dish, with a comparison to the previous period. | `ledger`, web `/` |
| **Food cost from recipes** | Recipes nest (a gravy inside a curry). Cost is computed over the whole graph from the latest supplier prices; an unknown cost shows as unknown, never as $0. A dish page flattens a plate to raw ingredients and has a price calculator. | `menu`, web `/menu`, `/menu/[id]` |
| **Receipts keep prices current** | A photo of a supplier receipt is read by Claude vision. The owner checks the lines the model was unsure about (least certain first); confirmed lines become ingredient prices and stock receipts. Every correction is stored as an evaluation label. | `receipts`, web `/receipts` |
| **Price watch and menu matrix** | When a receipt moves a price, DineOS shows which dishes it hit, splits the change exactly by ingredient, and puts a weekly dollar figure on it. Dishes are classed into stars, plowhorses, puzzles and dogs. | `GET /v1/reports/margin-watch`, `/menu-matrix` |
| **Stock, par levels, waste** | Append-only stock movements, on-hand computed from the latest count plus later movements, counts as server-side deltas, low-stock alerts that fire once, a waste log with reason and photo that posts to the ledger. | `inventory`, web `/stock`, `/ingredients` |
| **Suppliers and purchase orders** | Suggested orders per supplier that top low and out items back up to par in whole packs, editable, then copied to the supplier as a message. | `GET /v1/stock/suggested-orders`, web `/purchase-orders`, `/suppliers` |
| **Unified order inbox** | Uber Eats, DoorDash and pickup webhooks plus POS CSV exports land in an append-only event log; orders are a projection that can be rebuilt by replay. The web Orders page updates live over Server-Sent Events. | `orders`, `integrations`, web `/orders` |
| **Customers (CRM-lite)** | Customers are derived from order events where a channel can identify them (pickup phone, platform customer id) and stored with minimal personal data: first name and last initial, last four digits, and a keyed hash. Repeat rate, new vs returning per week, top dishes and channel mix per customer; the page says what share of orders it could identify. | `orders` (`/v1/customers`, `/v1/reports/customers`), web `/customers` |
| **Scheduling** | A weekly shift grid in the restaurant's timezone. Double-booking a person is impossible: the database refuses it. Labor cost feeds the profit report. | `scheduling`, web `/schedule` |
| **Closing checklist** | Recurring daily checklists, offline-safe check-offs, optional photo proof, overdue alerts. The Android app is the main client; the web page edits templates and shows completion history. | `checklists`, web `/checklists` |
| **Alerts and push** | An alerts inbox (price changes, low stock, overdue checklist) and Firebase Cloud Messaging push, off until credentials are set. | `alerts`, `push`, web `/alerts` |
| **Accounts and teams** | Self-serve sign-up creates a restaurant and its owner, with an onboarding checklist; invite managers and staff by link; password reset by email; one login can belong to several restaurants and switch between them; staff see a reduced app. | `auth`, `onboarding`, web `/signup`, `/invite`, `/settings/team` |
| **Integrations and fees** | Connect Uber Eats through Uber's sign-in, DoorDash and pickup by signed webhook; set each channel's commission and fixed fee so the ledger books them. | `integrations`, web `/settings/integrations`, `/settings/fees` |

## Screenshots

<table>
<tr>
<td width="50%"><img src="design/screenshots/price-watch.png" alt="Price watch: ingredient price changes, the dishes they affected, and the weekly cost"></td>
<td width="50%"><img src="design/screenshots/menu-matrix.png" alt="Menu matrix: dishes plotted by plates sold and margin per plate"></td>
</tr>
<tr>
<td><b>Price watch.</b> What changed, what it did to each dish, and the weekly cost.</td>
<td><b>Menu matrix.</b> The plot, and the same dishes in words with advice.</td>
</tr>
<tr>
<td><img src="design/screenshots/receipt-review.png" alt="Receipt review: the receipt on the left, extracted lines on the right, least certain first"></td>
<td><img src="design/screenshots/profit-dark.png" alt="Profit page in dark mode"></td>
</tr>
<tr>
<td><b>Receipt review.</b> Least certain lines first; nothing is saved until every line is decided.</td>
<td><b>Dark mode</b> is designed, not inverted, and every color pair is contrast-checked in both themes.</td>
</tr>
<tr>
<td><img src="design/screenshots/schedule-dark.png" alt="Weekly shift grid with labor cost per day"></td>
<td><img src="design/screenshots/phone.png" alt="Profit page in the phone layout with a bottom tab bar" width="240"></td>
</tr>
<tr>
<td><b>Schedule.</b> Week grid in the restaurant's timezone, labor per day.</td>
<td><b>Phone layout.</b> Bottom tab bar on a phone.</td>
</tr>
</table>

## Architecture

A modular monolith on one Postgres. Each box is a container in `infra/docker-compose.yml`, except the external services.

```mermaid
flowchart LR
    owner(["Owner / staff"])
    delivery["Uber Eats, DoorDash,<br/>pickup webhooks"]
    pos["POS CSV export"]

    subgraph clients["Clients"]
        web["Web dashboard<br/>Next.js, BFF"]
        android["Android app<br/>Room + WorkManager"]
    end

    subgraph backend["Backend"]
        api["API<br/>FastAPI, stateless,<br/>--scale api=N"]
        worker["worker<br/>Postgres job queue<br/>+ outbox relay"]
        celery["celery<br/>order projection"]
    end

    subgraph state["State"]
        pg[("PostgreSQL<br/>RLS, ledger, event log,<br/>job queue, order outbox")]
        redis[("Redis<br/>Celery broker, pub/sub,<br/>rate limits")]
        s3[("SeaweedFS (S3 API)<br/>receipt, waste, proof photos")]
    end

    claude["Claude API<br/>vision, behind an adapter"]
    fcm["Firebase Cloud<br/>Messaging"]

    owner --> web
    owner --> android
    web -->|"REST /v1, tokens in<br/>httpOnly cookies"| api
    web <-.->|"SSE live orders"| api
    android -->|"REST /v1, idempotent ops"| api
    delivery -->|"signed webhooks"| api
    pos -->|"presigned PUT"| s3
    web -->|"presigned PUT"| s3
    android -->|"presigned PUT"| s3
    api --> pg
    api -->|"presign only"| s3
    api --> redis
    worker --> pg
    worker --> s3
    worker -->|"receipt photos"| claude
    worker -->|"push"| fcm
    worker -->|"outbox rows"| redis
    redis --> celery
    celery --> pg
    celery -->|"publish order"| redis
    fcm -.-> android
```

**Why this shape**

- **Postgres is the system of record for everything that must not be lost**: business data, the append-only event log, the ledger, the job queue and the order outbox. A job or outbox row is written in the same transaction as the change that caused it, so there is no dual-write problem. An insert trigger sends `NOTIFY`, so the worker wakes at once instead of waiting for its next poll; done jobs are pruned hourly.
- **Celery is used where throughput matters, not for correctness.** Webhooks write the raw event and an outbox row in one transaction; a relay moves outbox rows to Celery on Redis and deletes them in the same transaction as the publish. A broker outage leaves the rows in place. Projection tasks are idempotent and take a per-order advisory lock.
- **The API never touches file bytes.** Clients upload straight to storage with a presigned URL.
- **The web app is a backend-for-frontend.** The Next.js server holds tokens in httpOnly cookies and calls the API server-side, so browser JavaScript never sees a token.
- **Redis holds only what can be lost or rebuilt**: the Celery broker, live-feed pub/sub (so any API replica can serve any stream) and rate-limit buckets. The limiter fails open.

### Modules

Modules call each other only through a public `service.py`. `import-linter` enforces it in CI, so extracting one into a service later is mechanical.

```mermaid
flowchart TB
    subgraph insight["Insight"]
        ledger["ledger<br/>postings, profit reports"]
    end
    subgraph ops["Operations"]
        receipts["receipts<br/>upload, extract, review, evals"]
        orders["orders<br/>event log, projection, replay, SSE"]
        integrations["integrations<br/>delivery webhooks"]
        scheduling["scheduling<br/>staff, shifts, labor"]
        checklists["checklists<br/>templates, runs, proof photos"]
    end
    subgraph spine["Spine"]
        menu["menu<br/>recipes, costing,<br/>price watch, matrix"]
        inventory["inventory<br/>ingredients, suppliers,<br/>prices, stock, waste"]
    end
    subgraph platform["Platform"]
        auth["auth<br/>JWT, memberships, invites"]
        alerts["alerts"]
        push["push<br/>FCM adapter"]
        jobs["job queue"]
    end

    ledger --> orders
    ledger --> menu
    ledger --> scheduling
    ledger --> inventory
    orders --> menu
    integrations --> orders
    receipts --> inventory
    receipts --> alerts
    menu --> inventory
    menu --> orders
    inventory --> alerts
    checklists --> alerts
    alerts --> push
```

## How the data flows

### A receipt photo becomes a price, and a price becomes a decision

```mermaid
sequenceDiagram
    autonumber
    actor Owner
    participant Web
    participant API
    participant S3 as Storage
    participant DB as Postgres
    participant Worker
    participant Claude

    Owner->>Web: photo of a supplier receipt
    Web->>API: ask for an upload URL
    API-->>Web: presigned PUT
    Web->>S3: upload the photo
    Web->>API: POST /v1/receipts
    API->>DB: insert receipt + parse job (one transaction)
    Worker->>DB: claim job (FOR UPDATE SKIP LOCKED)
    Worker->>Claude: image, structured output schema
    Claude-->>Worker: lines with confidence
    Worker->>DB: save lines (cached by image hash)
    Owner->>Web: review, least certain lines first
    Web->>API: confirm (If-Match, every line decided)
    API->>DB: prices + stock receipts + eval labels + alert if a price moved
    Note over API,DB: Menu costs, price watch and the ledger's<br/>food cost all read the new price
```

### A sale becomes a balanced ledger entry and a live order

```mermaid
flowchart LR
    hook["Webhook or<br/>CSV import"] --> events[("order_events<br/>append-only,<br/>sequence per order")]
    hook --> outbox[("order_outbox<br/>same transaction")]
    outbox --> relay["relay"] --> celery["Celery task"]
    celery --> orders["orders<br/>projection"]
    celery -->|"after commit"| pubsub["Redis pub/sub"] --> sse["SSE to the web<br/>and any client"]
    orders -->|"same transaction"| job["post_order job"] --> ledger[("ledger<br/>entries per transaction<br/>sum to zero")]
    ledger --> report["Profit by day,<br/>channel and dish"]
    shifts["Schedule<br/>labor cost"] --> report
```

A redelivered webhook is a no-op. A corrected order is a new event: the ledger reverses the old posting and posts the new one, so the books always net to the latest version and nothing is edited.

## Engineering decisions worth reading

| Decision | Why | Where |
|---|---|---|
| **Tenant isolation in the database** | Every table has `tenant_id` and a Postgres row-level security policy; the API connects as a non-superuser. One forgotten `WHERE` cannot leak another restaurant's data. A test proves cross-tenant reads return nothing. | `backend/migrations/versions/0001_tenants_inventory.py`, `backend/tests/test_rls.py` |
| **Double-entry, append-only ledger** | A deferred constraint trigger refuses to commit a transaction whose entries don't sum to zero. The app role has no `UPDATE` or `DELETE` on the books; corrections are reversing entries. | `backend/migrations/versions/0012_ledger.py`, `backend/app/ledger/` |
| **Event log plus projection for orders** | Platforms deliver at least once and out of order. Raw events are append-only, orders are rebuilt from them, and dedup is by platform event id and sequence, not content, so A, then B, then A converges to A. | `backend/app/orders/`, `0019_order_outbox.py` |
| **Outbox before the broker** | Enqueue is transactional with the state change; the relay deletes a row only in the transaction that published it. Broker down means rows wait, never vanish. | `backend/app/orders/tasks.py` |
| **Live feed that scales out** | Each SSE connection subscribes to a per-restaurant Redis channel, so any API replica serves any client. Heartbeats, and `Last-Event-ID` resume from a backlog. | `backend/app/orders/stream.py` |
| **Postgres as the job queue** | `SELECT ... FOR UPDATE SKIP LOCKED`, handler in a savepoint inside the claiming transaction, `LISTEN/NOTIFY` to wake the worker. One fewer system, and enqueue is transactional. Load-tested with and without the trigger: it does not cost throughput. | `backend/app/jobs.py`, `docs/architecture.md` |
| **Reports that stay fast at two years** | A `ledger_daily` rollup is written with each posting, stock reads only movements since the last count, and planner statistics are kept fresh during bulk imports (a stale plan made one ledger lookup over 100x slower under load). | `docs/architecture.md` |
| **No double-booked shifts, guaranteed** | An exclusion constraint over a `tstzrange` makes overlapping shifts for one person impossible, even under concurrent edits. The UI explains it; the database enforces it. | `backend/migrations/versions/0008_scheduling.py` |
| **Stock as signed deltas** | Append-only movements with client-generated UUIDv7 ids make offline writes idempotent and commutative. A count is converted to a delta server-side at the count's timestamp. | `backend/migrations/versions/0014_stock.py` |
| **Recipe cycles blocked by a trigger** | A recursive CTE under a per-tenant advisory lock stops A to B to A on every write path, including two concurrent edits that would each pass alone. | `backend/migrations/versions/0003_recipe_cycle_guard.py` |
| **Exact cost attribution** | Recipe cost is linear in ingredient prices, so re-costing with one price changed at a time splits a cost move into shares that add up exactly, through shared sub-recipes too. | `backend/app/menu/costing.py` |
| **Money is never a float** | Integer cents or exact `Decimal` end to end, rounded once at the output boundary. Cost and margin on screen always add up to the price. | `backend/app/money.py` |
| **Refresh-token rotation with reuse detection** | Short-lived access JWTs plus opaque refresh tokens stored as hashes. Replaying a used refresh token revokes the whole family. | `backend/app/auth/service.py` |
| **HTTP-native concurrency** | `ETag` / `If-Match` on a version column (412 on a stale write), client UUIDv7 ids for idempotent creates, cursor pagination, RFC 9457 errors. | `backend/app/api.py`, `backend/app/crud.py` |
| **The model is measured, not trusted** | Owner corrections are stored next to the model's output. A CLI harness scores per-field accuracy, cost and latency per model and prompt version, and calibrates the confidence threshold. It is never run in CI. | `backend/app/receipts/evals.py` |
| **One design-token source, contrast-checked** | Colors live in `design/tokens.json`. The generator refuses to emit CSS if a text or chart pair is below WCAG AA in either theme; the Android repo generates its theme from the same file. CI fails on drift. | `design/build-tokens.mjs` |

## Metrics

Measured on a laptop (Docker Desktop, Postgres 18), not production hardware. Method, raw numbers and what limits each one: [`docs/architecture.md`](docs/architecture.md).

| Metric | Value |
|---|---|
| Ingestion correctness, 10,000 orders over 4 restaurants (~16.5k signed webhooks: 25% resent, 30% edited, out-of-order deliveries) | 0 lost, 0 doubled, 0 stale, 0 unbalanced ledger transactions, in every run |
| Webhooks acknowledged, 64 concurrent senders, 4 API containers | 332 per second (median of 3), p50 204 ms, p99 479 ms |
| Webhook to live event on the web (SSE), two-year dataset, 1 API container, one at a time | p50 42 ms, p95 121 ms |
| Read endpoints on two years of data (208k orders, 1.75M ledger entries) | every measured endpoint under 200 ms p95, one request at a time; stock list 2,264 to 17 ms p95 after the fix |
| Throughput limit | Postgres WAL flush (11.5 ms per flush under load on this disk), measured with `pg_stat_io` |
| Backend tests | 223 test functions against a real Postgres and Redis |
| Receipt extraction accuracy, cost per receipt, latency | TBD, measure (harness is built; needs confirmed real receipts and an API key) |
| Time saved per week vs the owner's baseline | TBD, measure |

## Run it locally

Requires Docker. Everything runs in Compose. The only paid dependency is the Claude API, and it is optional.

```bash
# 0. Local secrets (dev values, DEV_MODE=1). Compose refuses to start without infra/.env.
cp infra/.env.example infra/.env

# 1. Start the stack: Postgres, Redis, storage, migrations, API, worker, celery, web
DEMO_LOGIN=1 docker compose -f infra/docker-compose.yml up --build -d

# 2. Seed a demo restaurant: four weeks of orders, shifts, recipes, receipts and price changes
docker compose -f infra/docker-compose.yml run --rm migrate python -m app.seed
```

Open <http://localhost:3000>. With `DEMO_LOGIN=1` the sign-in form is prefilled (`demo@dineos.dev`). The API's interactive docs are at <http://localhost:8000/docs>.

Slow-query statistics: Postgres preloads `pg_stat_statements`. A data volume created before 2026-12-02 needs it enabled once: `docker compose -f infra/docker-compose.yml exec postgres psql -U dineos -c 'CREATE EXTENSION IF NOT EXISTS pg_stat_statements'`.

Demo dates are relative to the day you seed. To refresh an old demo: `... run --rm migrate python -m app.seed --reset`.

To parse real receipt photos, set `ANTHROPIC_API_KEY` before `up`; without it, parse jobs retry with backoff and everything else works. For local scans without a key, set `DEV_FAKE_EXTRACTOR=1`: the worker then returns a canned receipt (ignored once a key is set; never use it in production). To turn on push, set `FCM_SERVICE_ACCOUNT_JSON` (see the Android repo for the app side). Delivery webhooks read `UBER_EATS_CLIENT_ID` / `UBER_EATS_CLIENT_SECRET` and per-integration secrets; they are empty by default.

<details>
<summary><b>Develop without Docker for the app code</b></summary>

```bash
# Infrastructure only
docker compose -f infra/docker-compose.yml up -d postgres redis seaweedfs

# Backend (Python 3.13, uv)
cd backend
cp .env.example .env
uv sync
uv run python -m alembic upgrade head
uv run python -m app.seed
uv run python -m uvicorn app.main:app --port 8001

# Web (Node 20), in a second terminal
cd web
npm ci
API_URL=http://127.0.0.1:8001 DEMO_LOGIN=1 npm run dev
```

</details>

The Android app lives in its own repository: [DineOS-android](https://github.com/PranjolDas10/DineOS-android).

## Tests and quality gates

CI (`.github/workflows/ci.yml`) runs four jobs on every pull request:

| Job | What it checks |
|---|---|
| **backend** | `ruff` lint and format, `mypy --strict`, `import-linter` module boundaries, migrations from scratch, `pytest` against a real Postgres and Redis |
| **web** | design tokens regenerate without drift (including the contrast check), ESLint, TypeScript, production build |
| **e2e** | Playwright against a real, seeded API: sign-in, receipt review, the schedule refusing an overlap, onboarding, the live order feed, and `axe-core` on every page in light and dark |
| **docker** | both images build |

Tests target the hard parts, not coverage numbers: a two-connection race that must fail when the shift constraint is removed, a ledger transaction that must not commit unbalanced, cross-tenant reads that must return nothing, a broker outage that must not lose an outbox row, and hand-derived expected values for every cost calculation. The Claude API is never called in tests or CI.

```bash
cd backend && uv run python -m pytest   # needs the Compose Postgres and Redis; stop the compose worker and celery first
cd web && npx playwright test           # needs a seeded API and the web server
```

**Ingestion load test** (not in CI: a 10k run takes about 10 minutes). It signs up 4 restaurants, fires signed pickup and Uber Eats webhooks with duplicates, edits, cancels and out-of-order deliveries, waits for the pipeline to drain, and exits non-zero if any order is missing, doubled, not at its latest version, or booked wrong in the ledger. Uber's API is replaced by `backend/loadtest/fake_uber.py`. Results and how to read them: `docs/architecture.md`.

```bash
CELERY_CONCURRENCY=8 docker compose -f infra/docker-compose.yml -f infra/loadtest.compose.yml \
  up -d --build --scale api-lt=4 --scale worker=4 api-lt worker celery fake-uber
docker compose -f infra/docker-compose.yml -f infra/loadtest.compose.yml \
  run --rm --no-deps loadgen python -m loadtest.run --orders 10000 --clients 64
docker compose -f infra/docker-compose.yml up -d --remove-orphans worker celery   # back to normal
```

## Repository layout

```
backend/     FastAPI app: one folder per module (models, schemas, service, router)
  app/         menu, inventory, orders, integrations, receipts, scheduling, checklists,
               ledger, alerts, push, auth
  migrations/  hand-written SQL migrations (RLS policies, triggers, constraints)
  tests/       pytest, real Postgres
web/         Next.js dashboard (App Router, server components, typed client from OpenAPI)
  e2e/         Playwright + axe-core
design/      tokens.json, the token generator, brand mark and favicon generator, screenshots
infra/       docker-compose.yml, Postgres role bootstrap
```

## Deploying

The Compose file is the deployment unit: the same images run locally and on a single VM. The production kit lives in `infra/`:

- `compose.prod.yml`: every secret required, development switches pinned off, restart policies, healthchecks, resource limits for a 4-OCPU/24 GB arm64 VM; only Caddy publishes ports. `compose.demo.yml` adds the public demo's sign-in button and allows the demo seed (the seed refuses to run anywhere else).
- `caddy/Caddyfile`: TLS for the web, API and files hosts, security headers, compression, unbuffered event streams.
- `backup/`: nightly `pg_dump` and a copy of uploads to off-site S3-compatible storage with retention, plus `restore.sh`.
- `terraform/oracle`: the Always Free Ampere VM, its network (SSH only from your address) and cloud-init.
- `prod-smoke.sh`: runs the production stack locally on ports 8080/8443 and checks TLS, sign-in, a signed webhook arriving on the live stream, a presigned upload and a backup restore, then removes it.

Settings template: `infra/prod.env.example`.

Production secrets (never copy `infra/.env.example` to a server):

| Variable | Why it must be set |
|---|---|
| `JWT_SECRET` | Signs access tokens. Compose has no default, and the API refuses to start with any value containing "insecure" (the public dev values) unless `DEV_MODE=1`. Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. |
| `DEV_MODE` | Leave unset (0) in production. `1` only for local development and CI. |
| `UBER_EATS_CLIENT_ID`, `UBER_EATS_CLIENT_SECRET`, `WEB_URL` | Uber Eats stores connect only through Uber's sign-in (proof the restaurant manages them). Register `WEB_URL/settings/integrations/uber-callback` as the redirect URI, scope `eats.pos_provisioning`. DoorDash claims stay pending until an operator runs `python -m app.integrations.cli verify <integration id>`. |
| `RECEIPT_PARSES_PER_MONTH`, `RECEIPT_TOKENS_PER_MONTH` | Optional (500 and 2,000,000). Each restaurant's monthly Claude budget, so one tenant can't use up the shared Anthropic limit. Also set a hard monthly limit in the Anthropic Console. |
| `BFF_SHARED_SECRET` | Same value on `api` and `web`. The web server forwards each browser's IP (the last `X-Forwarded-For` entry, written by the reverse proxy in front of it) and the API believes it only with this secret, so sign-in limits are per person, not per web server. Run the web behind exactly one proxy (Caddy) that overwrites `X-Forwarded-For`, and never expose the web port directly: without that proxy a caller can choose the forwarded IP (and leave `BFF_SHARED_SECRET` unset until the proxy exists). |
| `FORWARDED_ALLOW_IPS` | The reverse proxy's address in front of the API, so phone requests are limited by their real IP (uvicorn reads it). |
| `REDIS_PASSWORD` | Redis carries the live order feed, the Celery broker and rate limits; Compose starts it with `--requirepass` and builds `REDIS_URL`/`CELERY_BROKER_URL` from it. Keep Redis on the private network. |
| `CUSTOMER_HASH_KEY` | Required outside `DEV_MODE` (the API refuses to start without it). Long and random; never change it, or every customer looks new. |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY` | Storage keys. SeaweedFS starts with them (`infra/seaweedfs/start.sh`) and then refuses every unsigned request; the API and worker use the same pair to sign presigned URLs. URL-safe characters only. The API refuses a secret containing "insecure" outside `DEV_MODE`. |
