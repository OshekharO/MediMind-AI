"""Backend configuration, loaded from environment variables only.

Secrets (Supabase service role key, database URL) are read here on the
server and nowhere else. They are never returned by any API response and
must never be copied into frontend code or VITE_-prefixed variables.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Accept .env at the repository root (documented) or in backend/
        # (where uvicorn --app-dir backend operators often put it),
        # depending on the working directory the server starts from.
        # Real environment variables always take precedence over files.
        env_file=(".env", "backend/.env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    supabase_service_role_key: str | None = None
    database_url: str | None = None
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def supabase_configured(self) -> bool:
        """True when server-side Supabase credentials are present."""
        return bool(self.supabase_url and self.supabase_service_role_key)

    @property
    def database_configured(self) -> bool:
        return bool(self.database_url or self.supabase_configured)


@lru_cache
def get_settings() -> Settings:
    return Settings()
