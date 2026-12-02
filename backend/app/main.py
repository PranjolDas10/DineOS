from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.gzip import GZipMiddleware

from app.alerts.router import router as alerts_router
from app.api import install_problem_handlers
from app.auth.router import restaurant_router
from app.auth.router import router as auth_router
from app.bodylimit import BodyLimit
from app.checklists.router import router as checklists_router
from app.config import settings
from app.db import engine, get_session
from app.integrations.router import router as integrations_router
from app.inventory.router import router as inventory_router
from app.ledger.router import router as ledger_router
from app.menu.router import router as menu_router
from app.observability import RequestContext, setup_logging, start_metrics_server
from app.onboarding.router import router as onboarding_router
from app.orders.customers_router import router as customers_router
from app.orders.router import router as orders_router
from app.push.router import router as push_router
from app.receipts.router import router as receipts_router
from app.scheduling.router import mine_router as my_shifts_router
from app.scheduling.router import router as scheduling_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    start_metrics_server(settings.metrics_port)  # internal port, never the public API
    yield
    await engine.dispose()


# Operation ids are the route function names ("today", not "today_v1_checklists_today_get"):
# the generated Kotlin client turns them into method names. A test keeps them unique.
# Interactive docs and the live spec only in development: the clients are generated from the
# committed web/openapi.json, and a public map of every route helps nobody but an attacker.
app = FastAPI(
    title="DineOS",
    lifespan=lifespan,
    generate_unique_id_function=lambda route: route.name,
    docs_url="/docs" if settings.dev_mode else None,
    redoc_url="/redoc" if settings.dev_mode else None,
    openapi_url="/openapi.json" if settings.dev_mode else None,
)
install_problem_handlers(app)
# Gzip bodies of 1 KB and up (lists and reports shrink 6 to 9 times; Android's OkHttp asks for
# it by default). Starlette skips text/event-stream, so the live order feed is never buffered.
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(RequestContext)
app.add_middleware(BodyLimit)  # outermost: refuse before anything reads the body
app.include_router(auth_router)
app.include_router(restaurant_router)
app.include_router(onboarding_router)
app.include_router(inventory_router)
app.include_router(menu_router)
app.include_router(receipts_router)
app.include_router(scheduling_router)
app.include_router(my_shifts_router)
app.include_router(checklists_router)
app.include_router(alerts_router)
app.include_router(orders_router)
app.include_router(customers_router)
app.include_router(ledger_router)
app.include_router(integrations_router)
app.include_router(push_router)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Never touches dependencies."""
    return {"status": "ok"}


@app.get("/readyz")
async def readyz(session: Annotated[AsyncSession, Depends(get_session)]) -> JSONResponse:
    """Readiness: can serve traffic, i.e. the database answers."""
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError):
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ok"})
