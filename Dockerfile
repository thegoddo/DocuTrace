FROM python:3.12-slim

# uv binary from the official image (pinned to the version used to build uv.lock).
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"
WORKDIR /app

# Install exactly what uv.lock pins (--frozen: fail rather than re-resolve), no dev deps.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

COPY app ./app
COPY migrations ./migrations
COPY scripts ./scripts

RUN useradd --create-home appuser
USER appuser

EXPOSE 8000
# Secrets (DATABASE_URL, JWT_SECRET) come from the platform's env, never the image.
# Migrations are a separate release step: `python -m app.migrate`.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
