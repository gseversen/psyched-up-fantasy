from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = (
        "postgresql+asyncpg://fantasy:fantasy_secret@localhost:5433/psyched_up"
    )
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_echo: bool = False
    ingestion_api_key: str = "dev-ingest-key"
    jwt_secret: str = "dev-jwt-secret-change-me-in-production"
    jwt_expire_hours: int = 720
    cookie_secure: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
