FROM ghcr.io/astral-sh/uv:0.13.13 AS uv
FROM python:3.12-slim

ENV UV_PROJECT_ENVIRONMENT=/opt/opsdesk \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/opsdesk/bin:$PATH"

COPY --from=uv /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY opsdesk ./opsdesk
COPY alembic.ini ./
COPY migrations ./migrations
RUN uv sync --locked --no-dev --no-editable
USER 10001:10001

CMD ["uvicorn", "opsdesk.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers", "--ws-max-size", "65536"]
