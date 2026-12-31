from datetime import datetime
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXUS_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    environment: str = "development"
    database_url: str = "sqlite:///./data/nexus_demo.db"
    cors_origins: list[str] = ["http://localhost:3000"]
    grid_api_key: SecretStr | None = None
    grid_central_url: str = "https://api-op.grid.gg/central-data/graphql"
    grid_series_state_url: str = "https://api-op.grid.gg/live-data-feed/series-state/graphql"
    grid_central_rpm: int = Field(default=15, ge=1, le=20)
    grid_series_global_rpm: int = Field(default=120, ge=1, le=180)
    grid_series_per_id_rpm: int = Field(default=5, ge=1, le=6)
    http_timeout_seconds: float = Field(default=20, gt=0)
    http_max_retries: int = Field(default=4, ge=0, le=8)
    bronze_retention_days: int = Field(default=30, ge=0)
    allow_real_bronze_storage: bool = False
    catalog_demo_seed: str = Field(default="nexus-private-demo-v1", min_length=1, max_length=128)
    historical_campaign: str = Field(default="phase03e-2026", pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    grid_pilot_approval_ref: str = ""
    grid_pilot_expires_at: datetime | None = None
    grid_match_pilot_approval_ref: str = ""
    grid_match_pilot_expires_at: datetime | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
