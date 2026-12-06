# DineOS — Architecture

## System context (C4 level 1)
```mermaid
flowchart LR
  owner([Owner]) -->|Android app| dineos[DineOS]
  owner -->|Web dashboard| dineos
  dineos -->|Receipt photos| claude[Claude API]
  pos[POS / delivery platforms] -->|Webhooks or CSV| dineos
  dineos -->|Push alerts| fcm[Firebase Cloud Messaging]
```

## Containers (C4 level 2)
```mermaid
flowchart TB
  android[Android app<br/>Compose + Room + WorkManager]
  web[Web dashboard<br/>Next.js]
  api[API<br/>FastAPI, stateless, N replicas]
  worker[Workers<br/>Postgres job queue, SKIP LOCKED<br/>+ Celery for order projection]
  pg[(PostgreSQL<br/>data + RLS + event log + jobs + outbox)]
  redis[(Redis<br/>Celery broker, live-feed pub/sub, rate limits)]
  s3[(S3-compatible storage<br/>photos)]
  claude[Claude API]

  android -->|REST /v1| api
  web -->|REST /v1| api
  android -->|presigned PUT| s3
  api --> pg
  api --> redis
  api -->|presign| s3
  worker --> pg
  worker --> s3
  worker --> claude
```

## Key flows
**Receipt upload**
1. App asks the API for a presigned PUT URL, then uploads the photo directly to S3.
2. App calls `POST /v1/receipts` with the object key and an `Idempotency-Key`. In one transaction the API inserts the receipt row and a `parse_receipt` job.
3. A worker claims the job, checks the content-hash cache, calls Claude, and writes extracted fields with confidences.
4. The owner reviews; confirmed lines become inventory deltas.

**Order webhook**
1. Verify the signature, then insert the raw event into the append-only event log, deduplicated by platform event id and sequence. Duplicates are no-ops.
2. In the same transaction, write an outbox row. A relay moves outbox rows to Celery and deletes each one in the transaction that published it.
3. Ack fast (SLO < 500ms). A Celery task projects the order from its events under a per-order advisory lock and publishes it to the live feed; heavy work happens off the request path.

**Ledger posting**
1. When an order is finalized, a `post_order_to_ledger` job runs (idempotent per order id).
2. It writes one ledger transaction with balanced entries: revenue, platform commission, fees, food cost (from the recipe-cost snapshot at sale time), packaging, labor allocation.
3. Entries are append-only. A refund or correction posts a reversing transaction.
4. A constraint trigger checks that each transaction's entries sum to zero.

**Shift scheduling**
- `shifts` has `EXCLUDE USING gist (tenant_id WITH =, staff_id WITH =, during WITH &&)` on a `tstzrange`. Two overlapping shifts for one person cannot both commit, even under concurrent edits.

## Where state lives
| Store | Holds | Can it be lost? |
|---|---|---|
| Postgres | All business data, raw events, jobs, refresh tokens, idempotency keys | No (backups) |
| Redis | Celery broker, live-feed pub/sub, rate-limit buckets | Yes: the outbox keeps unpublished work in Postgres |
| S3-compatible storage | Receipt, waste and checklist photos | No |
| Android Room | Local copy + pending operation queue | Pending ops must sync first |

## Capacity estimate
These are **design-target assumptions**, not measurements. Replace with real numbers when measured.

| Quantity | Today (1 tenant) | Design target (1,000 tenants) |
|---|---|---|
| Orders/day | ~200 (assumed) | ~200k |
| Avg order rate | ~0.002/s | ~2.3/s |
| Writes/order (event, order, items, job) | ~5 | ~5 -> ~12 writes/s avg |
| Peak (dinner rush ~10x) | — | ~120 writes/s |
| Raw event size | assume ~5 KB | ~1 GB/day, ~365 GB/year |
| Receipts/day | ~5 (assumed) | ~5k -> LLM calls ~0.06/s avg |

Conclusion: a single Postgres primary handles the write load with large headroom (it sustains thousands of simple writes/sec on modest hardware). Storage growth of the event table is the first real pressure.

## SLOs (targets)
- p95 read latency < 200ms
- Webhook ack < 500ms
- Receipt photo -> reviewable < 30s (p95)
- Sync: pending ops drain within 60s of connectivity

## Measured: order ingestion under load (2026-11-30)
How to run: README "Ingestion load test". Script: `backend/loadtest/run.py`; how it works and why each fix: `docs/teachings.md` section 41.

**Machine:** Windows 11 laptop, Docker Desktop 29.1 (WSL2 VM: 22 CPUs, 16 GB), Postgres 18 with default settings (`shared_buffers` 128 MB, `synchronous_commit` on), WAL fsync 2.4 ms alone (`pg_test_fsync`), 11.5 ms under load. Load generator in a container on the Compose network.
**Workload per run:** 10,000 orders over 4 restaurants, half pickup, half Uber Eats (fake Uber API), 30% edited, 3% cancelled, 25% of deliveries resent (half at the same instant), half of the multi-version orders delivered out of order: about 16,560 signed webhooks and 13,254 order versions. Seed 1, 64 concurrent clients in 4 sender processes.
**Config:** 4 API containers, 4 `app.worker` processes, 1 Celery container with 8 processes.

| Metric (3 runs at that config) | Median | Range |
|---|---|---|
| Correctness violations (lost, doubled, stale, unbalanced ledger, failed jobs) | 0 | 0-0 |
| Webhooks acked per second | 113 | 110-123 |
| Webhook ack p50 / p95 / p99 | 514 / 1,268 / 1,712 ms | p50 400-516 |
| Pickup webhook -> order projected, p50 / p99 | 9.7 / 15.1 s | p50 4.2-12.1 s |
| Uber webhook -> order projected, p50 / p99 | 74 / 80 s | p50 63-82 s |
| Orders projected per second (first receipt to last projection) | 45 | 43-52 |
| Pipeline fully drained (ledger and stock jobs too) after the last send | 396 s | 362-440 s |

Across all six completed 10k runs (several configs) there were 0 duplicate projections and 0 orders left at an older version. One run (8 workers) caught one webhook answered 500 after a 30 s wait for a DB connection; senders retry that, and so does the harness now.

**Why not double: the limiter is Postgres's WAL flush.** Each commit waits for its WAL to reach disk and one flush runs at a time. Under load a flush took 11.5 ms and the WAL was flushing 99% of the time (`pg_stat_io`, `track_wal_io_timing`); `LWLock:WALWrite` was the top wait in every sample. Evidence it is the shared ceiling: 8 workers acked 86 webhooks/s against 113 with 4 (more writers, longer queue at the flush), and each worker process sat around half a core, waiting rather than computing. The webhook ack rate is also close to the API's own limit: during the send the 4 API containers (one Python process each) averaged 39-96% of a core and three of them peaked at 97-99%. On a server disk a flush is well under a millisecond, so the absolute numbers here are the laptop's.

**Before and after the fixes in this slice** (2,000 orders, 1 API, 1 worker, Celery x2, 1 sender process; one run each, so treat small differences as noise):

| Metric | Before | After |
|---|---|---|
| Uber webhook -> projected, p50 / p99 | 157 / 295 s | 21 / 25 s |
| Pipeline drained after the last send | 373 s | 166 s |
| Webhooks acked per second (API-bound, untouched) | 73 | 67 |
| Pickup webhook -> projected, p50 | 0.34 s | 0.64 s (Uber orders now reach Celery during the burst instead of minutes later) |

At 10k orders the before stack had projected 6,911 of 10,000 orders and still had 14,782 jobs queued 24 minutes after the first send; it was stopped there.

**SLO check:** "Webhook ack < 500 ms" holds only at p50 at 64 concurrent senders on this machine; p95 is 1.3 s. A real restaurant sends a few webhooks per minute.

### Re-measured with the worker wake-up triggers (2026-12-03)
Migration 0032 added `NOTIFY dineos_wake` on every insert into `jobs` and `order_outbox`. Postgres takes a database-wide lock when a transaction that sent a NOTIFY commits, so the open question was whether that serializes the pipeline. Same harness and config as above (10,000 orders, seed 1, 64 clients, 4 API containers, 4 workers, Celery x8), run in a separate compose project on the same laptop, `shared_buffers` 128 MB as before (the dev stack now sets 256 MB plus `pg_stat_statements`, which I kept out of the comparison except that it was loaded). A control disabled both triggers (`ALTER TABLE ... DISABLE TRIGGER`); the workers then only poll, every second. Every run: 0 lost, doubled, stale or unbalanced (0 duplicates), all 16.5k webhooks answered 200.

| Metric | 2026-11-30 (3 runs, no triggers) | NOTIFY on (3 runs, median / range) | NOTIFY off (2 runs) |
|---|---|---|---|
| Webhooks acked per second | 113 | 332 / 266-373 | 272, 235 |
| Ack p50 / p99 | 514 ms / 1.7 s | 204 ms / 479 ms (p50 180-253, p99 421-586) | 224 / 652 ms, 222 / 1,233 ms |
| Orders per second end to end | 45 | 37 / 15-42 | 45, 39 |
| Drained after the last send | 396 s | 222 s / 191-616 s | 163 s, 189 s |

**NOTIFY does not hurt throughput, so nothing was changed.** The ack rate and latency with triggers on are no worse than with them off (332 vs 272 and 235 per second), and orders per second overlap (the one slow NOTIFY-on run is explained below). It does show up as the top wait: `Lock:object` (the NOTIFY commit lock) was 3,557, 4,034 and 5,740 of the sampled active-backend waits with triggers on and absent with them off, where `LWLock:WALWrite` led instead. Why that wait does not lower the rates is a guess: commits queue on the WAL flush anyway, so the lock moves the queue rather than lengthening it. What is established is only that the lock is visible and the rates are not lower; a server disk (flush well under 1 ms) changes how much it matters, so measure again on the deploy VM.

**Why acks are 3x faster than on 11-30 (inferred, not isolated):** it holds with triggers off too, so it is not NOTIFY. Code and settings changed in between (JIT off removed 100-300 ms of compile time per new query shape in #57; the pool and logging changes in #58). Treat 113 as the old baseline and 332 as today's, not as the effect of one change.

**The slow tail (15 orders/s, 616 s) is a planner problem, not NOTIFY.** In that run the backlog sat at 13-18k `post_order` jobs for ten minutes with 3-4 backends on CPU. `pg_stat_statements` over the five runs: the ledger lookup in `ledger.service.post_order` (find the live sale of an order, to reverse it) averaged 31 ms and 23,809 buffer hits per call, max 1.6 s, 1,566 s of the database's total time, against 0.2 ms when well planned. `EXPLAIN` on a restaurant mid-load showed Postgres choosing `ledger_transactions_day_idx` (all of the restaurant's rows, filtered by order id; "Rows Removed by Filter: 810" and growing) instead of `ledger_transactions_order_idx`; after `ANALYZE ledger_transactions` the same query used the order index: 1.25 ms -> 0.14 ms. Cause: a restaurant that streams in 10k orders is not in the table statistics yet (autoanalyze fires after 10% growth), so both indexes look equally cheap and the wrong one wins. Real-life trigger: onboarding a restaurant with a bulk history import. It predates the triggers (the 11-30 drain was 396 s). Removing the `ORDER BY ... LIMIT 1` from the query did not change the plan, so I did not ship that. **Fixed (migration 0033):** `autovacuum_analyze_scale_factor = 0.01` / threshold 500 on the ledger and order tables, plus an `ANALYZE` of orders and order_events at the end of the import and replay jobs (the ledger is written after the import commits, so only the autovacuum setting covers it). Scratch Postgres, 5,000 orders loaded in one transaction beside 70k others: the lookup read 1,500,197 buffers with the default settings and 13 buffers (0.23 ms) once autovacuum had analyzed under the new settings. The 10k-order load test has not been re-run with it.

## Measured: two years of data (2026-12-02)
Scratch copy of the dev DB scaled to two years (208k orders, 1.75M ledger entries, 1.22M stock movements), one API container, perf.md method (p50 / p95 ms, sequential; "c20" = p50 with 20 requests at once).

| Endpoint | before F2 | after F2 | Fix |
|---|---|---|---|
| /v1/stock | 1,651 / 2,264, c20 9,466 | 13 / 17, c20 329 | movements since the last count only (#56) |
| suggested orders | 1,628 | 23 | same (#56) |
| reports/margin-watch 28 d | 260 / 349 | 31 / 72 | window-first sales query, JIT off (#57) |
| reports/menu-matrix 28 d | 249 / 306 | 25 / 62 | same (#57) |
| orders/unmatched 28 d | 146 / 226 | 15 / 17 | same (#57) |
| reports/profit 7 d | p95 1,304, c20 2,843 | p95 54, c20 365 | ledger_daily rollup (#57) |
| checklists/runs (20) | 88-120 | 13-14 | N+1 removed (#57), cached S3 client (#58) |
| webhook -> SSE event | 397 / 570 | 42 / 121 | LISTEN/NOTIFY worker wake (#58) |

**SLO check:** every endpoint measured is now under the 200 ms p95 read target at two years, one at a time. At 20 concurrent requests on one process, heavy reports (profit 28 d c20 716 ms) are still above it; next step is more uvicorn workers.

## Bottlenecks in order, and the fix
0. **Measured first (load test above): commit latency (WAL flush).** Fewer commits per order (batch the ledger and stock jobs of one order into one transaction), or `synchronous_commit = off` for idempotent jobs, which can safely rerun after a crash. Measure on the deploy disk before choosing.
1. **Event table growth.** Monthly native partitioning; archive old partitions to S3 (Parquet).
2. **Job queue churn and poll load.** Done: LISTEN/NOTIFY wakes the worker, done jobs older than 7 days are pruned hourly. Next: autovacuum tuning, partition jobs. Beyond that: CDC (Debezium) into SQS/Kafka.
3. **LLM rate limits and cost.** Content-hash cache, Batch API for non-urgent receipts, route easy receipts to the cheapest model, Textract fallback via the adapter.
4. **Read load on dashboards.** Done for profit: `ledger_daily` rollup written with each posting. Next: read replica.
5. **Noisy neighbors.** Per-tenant rate limits; move large tenants to their own database (tenant_id makes it a data move).
6. **Independent scaling of the order inbox.** Extract the module into a service; boundaries are already enforced by import-linter.

## Scaling seams already in place
Stateless API, idempotent jobs, idempotency keys, UUIDv7 IDs, tenant_id + RLS, enforced module boundaries, adapters for external calls, presigned uploads, cursor pagination, observability. None of these add a new system; each makes a known scaling step cheap later.

## Decisions
Short log: `docs/decisions.md`. Larger decisions: `docs/adr/`.
