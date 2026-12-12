"""Backend configuration, loaded from environment variables only.

Secrets (Supabase service role key, database URL) are read here on the
server and nowhere else. They are never returned by any API response and
must never be copied into frontend code or VITE_-prefixed variables.
"""

from functools import lru_cache
from urllib.parse import urlparse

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

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    def require_production_config(self) -> None:
        """Fail fast in production when required configuration is absent.

        Development keeps the deliberate degraded-without-database
        behaviour (honest not_configured health, fail-closed retrieval).
        Production must not silently start in that state: a deploy
        missing its Supabase pair, or still pointing CORS at localhost,
        is a misconfiguration, not a degraded mode. The error names
        variables only, never values.
        """
        if not self.is_production:
            return
        missing: list[str] = []
        if not self.supabase_url:
            missing.append("SUPABASE_URL")
        if not self.supabase_service_role_key:
            missing.append("SUPABASE_SERVICE_ROLE_KEY")
        local_hosts = {"localhost", "127.0.0.1", "::1"}
        origins = self.cors_origin_list
        if (
            not origins
            or "*" in origins
            or any(
                (urlparse(origin).hostname or "") in local_hosts for origin in origins
            )
        ):
            missing.append(
                "CORS_ORIGINS (exact deployed frontend origin, no localhost or *)"
            )
        if missing:
            raise RuntimeError(
                "Missing required production configuration: " + ", ".join(missing)
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
