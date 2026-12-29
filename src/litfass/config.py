"""Runtime configuration, loaded from ``EVENTS_*`` environment variables."""

from functools import lru_cache
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Qwen3-Embedding is instruction-aware: queries carry a task prefix, documents do not.
DEFAULT_QUERY_PREFIX = (
    "Instruct: Given a question about local events, exhibitions or videos, "
    "retrieve the listings that answer it\nQuery: "
)


class Settings(BaseSettings):
    """Server and CLI settings."""

    model_config = SettingsConfigDict(env_prefix="EVENTS_", extra="ignore")

    database_url: SecretStr
    """libpq connection string, e.g. ``postgresql://events:pw@localhost:5432/events``."""

    mcp_token: SecretStr | None = None
    """Static bearer token required on every MCP request. Unset disables auth (local development only)."""

    host: str = "0.0.0.0"  # noqa: S104 - meant to run in a container; restrict access at the network
    port: int = 8000
    metrics_port: int = 9090

    embedding_base_url: str | None = None
    """OpenAI-compatible base URL, e.g. ``http://localhost:8080/v1``. Unset disables semantic search."""
    embedding_model: str = "Qwen3-Embedding-0.6B-8bit"
    embedding_dimensions: int = 1024
    embedding_api_key: SecretStr = SecretStr("local")
    embedding_query_prefix: str = DEFAULT_QUERY_PREFIX
    embedding_timeout_sec: float = 5.0
    embedding_retry_after_sec: float = 60.0
    """After a failed call, skip the endpoint for this long instead of waiting on every query."""
    semantic_max_distance: float = 0.75
    """Cosine distance beyond which a vector hit is not a match. Calibrated on Qwen3-Embedding-0.6B:
    relevant listings sat at 0.49-0.64, unrelated ones at 0.83 and up."""

    timezone: str = "Europe/Berlin"
    """Zone used to read bare dates (``2026-11-21``) in tool arguments and to render times."""

    home_lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    home_lon: Annotated[float, Field(ge=-180, le=180)] | None = None
    """Where distances are measured from unless a question says ``near``."""
    default_max_km: Annotated[float, Field(ge=0)] = 20.0
    """Radius around home for questions that name no place or radius. 0 switches it off: everything is listed, with
    its distance."""
    geocoder_url: str = "https://nominatim.openstreetmap.org/search"
    """Looks up ``near``."""
    user_agent: str = "litfass (+https://github.com/stkr22/litfass)"

    travel_time_url: str | None = None
    """MCP endpoint of travel-time-mcp, e.g. ``http://localhost:8001/mcp``. Unset: no travel times."""
    travel_time_token: SecretStr = SecretStr("")
    travel_time_timeout_sec: float = 20.0

    metrics_refresh_sec: float = 60.0

    @model_validator(mode="after")
    def _both_coordinates(self) -> Self:
        if (self.home_lat is None) != (self.home_lon is None):
            raise ValueError("home_lat and home_lon go together")
        return self

    @property
    def home(self) -> tuple[float, float] | None:
        """Home as ``(lat, lon)``."""
        return None if self.home_lat is None or self.home_lon is None else (self.home_lat, self.home_lon)

    @property
    def tz(self) -> ZoneInfo:
        """Configured zone as a ``ZoneInfo``."""
        return ZoneInfo(self.timezone)


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings instance."""
    return Settings()
