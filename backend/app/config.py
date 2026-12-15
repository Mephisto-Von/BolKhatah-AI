"""Application settings, loaded from backend/.env."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


def _default_sqlite_url() -> str:
    # Forward slashes keep the SQLAlchemy URL valid on Windows.
    db_path = str(BASE_DIR / "bolkhata.db").replace("\\", "/")
    return f"sqlite:///{db_path}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = _default_sqlite_url()

    # Login. AUTH_SECRET signs the tokens; generate one with:
    #   python -c "import secrets; print(secrets.token_urlsafe(32))"
    auth_secret: str = ""
    token_ttl_hours: int = 168  # 7 days
    # Used by `python -m app.seed` to create or repair the shop login.
    shop_username: str = "shop"
    shop_password: str = ""

    # Trusted proxy addresses for the login rate limit, comma-separated.
    # Empty (default) = trust no proxy: the direct IP is used, which is right
    # for local/LAN runs. On a public host set this to the host proxy IP (for
    # example "127.0.0.1" when the proxy runs on the same machine), or "*"
    # only when the host guarantees clients cannot forge forwarded headers.
    # Only then may X-Forwarded-For override the direct IP.
    trusted_proxy_hosts: str = ""

    stt_provider: str = "auto"  # auto | openai | groq
    stt_model: str = "whisper-1"
    groq_stt_model: str = "whisper-large-v3"

    llm_provider: str = "auto"  # auto | openai | gemini | groq | offline
    openai_llm_model: str = "gpt-4o-mini"
    gemini_llm_model: str = "gemini-2.0-flash"
    groq_llm_model: str = "openai/gpt-oss-120b"

    openai_api_key: str = ""
    groq_api_key: str = ""
    gemini_api_key: str = ""

    # The last two are the native app (Android WebView / iOS WKWebView).
    cors_origins: str = (
        "http://localhost:3000,http://127.0.0.1:3000,"
        "https://localhost,capacitor://localhost,http://localhost"
    )
    max_upload_mb: int = 15

    # Daily automatic backup of the SQLite file (see app/auto_backup.py).
    # On by default. Empty backup_dir = a "backups" folder next to bolkhata.db.
    backup_enabled: bool = True
    backup_dir: str = ""
    backup_interval_hours: float = 24
    backup_keep: int = 14

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def resolved_stt_provider(self) -> str | None:
        """Return 'openai', 'groq' or None when no STT key is configured."""
        choice = self.stt_provider.lower()
        if choice == "openai":
            return "openai" if self.openai_api_key else None
        if choice == "groq":
            return "groq" if self.groq_api_key else None
        if self.groq_api_key:
            return "groq"
        if self.openai_api_key:
            return "openai"
        return None

    def resolved_llm_provider(self) -> str:
        """Return 'openai', 'gemini', 'groq' or 'offline'."""
        choice = self.llm_provider.lower()
        if choice == "openai":
            return "openai" if self.openai_api_key else "offline"
        if choice == "gemini":
            return "gemini" if self.gemini_api_key else "offline"
        if choice == "groq":
            return "groq" if self.groq_api_key else "offline"
        if choice == "offline":
            return "offline"
        if self.openai_api_key:
            return "openai"
        if self.gemini_api_key:
            return "gemini"
        if self.groq_api_key:
            return "groq"
        return "offline"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
