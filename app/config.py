from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables (or a local, git-ignored .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Used by the running app. On Neon: the *pooled* connection string.
    database_url: str
    # Used by `python -m app.migrate`. On Neon: the *direct* connection string.
    # Order: MIGRATION_DATABASE_URL, then DATABASE_URL_UNPOOLED (the name
    # `neon init` writes), then DATABASE_URL (fine for local Postgres).
    migration_database_url: str | None = None
    database_url_unpooled: str | None = None

    @property
    def migrations_url(self) -> str:
        return self.migration_database_url or self.database_url_unpooled or self.database_url

    # HMAC key for signing JWTs (HS256). Generate with:
    #   python -c "import secrets; print(secrets.token_urlsafe(48))"
    jwt_secret: str
    jwt_ttl_minutes: int = 60
    jwt_issuer: str = "docutrace"


@lru_cache
def get_settings() -> Settings:
    return Settings()
