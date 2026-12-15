import logging

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.db import get_engine
from app.routers import answers, auth, events

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="DocuTrace", version="0.1.0")
app.include_router(auth.router)
app.include_router(events.router)
app.include_router(answers.router)


@app.get("/healthz")
def healthz() -> dict:
    """Liveness: the process is up. No DB call."""
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> JSONResponse:
    """Readiness: we can reach the database and the schema is migrated."""
    try:
        with get_engine().connect() as conn:
            latest = conn.execute(text("SELECT max(version) FROM schema_migrations")).scalar()
        return JSONResponse({"status": "ready", "schema_version": latest})
    except Exception as exc:  # report, don't crash
        return JSONResponse({"status": "not_ready", "error": type(exc).__name__}, status_code=503)
