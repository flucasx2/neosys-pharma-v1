from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "NeoSys Pharma"
    environment: str = "development"

    auth_cookie_secure: bool = True
    auth_session_minutes: int = 480

    database_url: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


def require_database_url() -> str:
    """Return the configured database URL only when database access is requested."""
    database_url = get_settings().database_url
    if database_url is None or not database_url.strip():
        raise RuntimeError(
            "DATABASE_URL must be configured before opening a database session."
        )
    return database_url
