import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.base import RequestResponseEndpoint

from opsdesk import activity, auth, hooks, settings, targets
from opsdesk.cache import redis
from opsdesk.config import config
from opsdesk.db import Db, engine
from opsdesk.events import feed
from opsdesk.logging import configure_logging
from opsdesk.terminal import terminal

log = logging.getLogger(__name__)
requests = Counter("opsdesk_http_requests_total", "HTTP requests", ["route", "method", "status"])


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    config()
    try:
        yield
    finally:
        await redis().aclose()
        await engine().dispose()


app = FastAPI(title="OpsDesk", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
for router in (
    auth.router,
    targets.router,
    settings.router,
    hooks.router,
    hooks.ingress,
    activity.router,
):
    app.include_router(router)
app.websocket("/api/events")(feed)
app.websocket("/api/terminal/{target_id}")(terminal)


@app.middleware("http")
async def observe(request: Request, call_next: RequestResponseEndpoint) -> Response:
    try:
        response = await call_next(request)
    except (RedisError, SQLAlchemyError):
        log.exception("Request dependency unavailable")
        response = JSONResponse({"detail": "Service dependency unavailable"}, status_code=503)
    route = request.scope.get("route")
    method = request.method if request.method in hooks.METHODS else "OTHER"
    requests.labels(getattr(route, "path", "other"), method, response.status_code).inc()
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(_: Request, exception: RequestValidationError) -> JSONResponse:
    # Pydantic errors can include raw passwords, SSH keys, and unsafe object input.
    errors = [
        {"loc": item["loc"], "msg": item["msg"], "type": item["type"]}
        for item in exception.errors()
    ]
    return JSONResponse({"detail": errors}, status_code=422)


@app.get("/health")
async def health(db: Db) -> dict[str, str]:
    await db.execute(text("SELECT 1"))
    await redis().ping()
    return {"status": "ready"}


@app.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})
