"""Environment-based configuration.

All values can be overridden with environment variables prefixed ``JOBHUNTER_``
or via the project-root ``.env`` file. Secrets (API keys, OAuth tokens) are NOT
configured here -- they live in the encrypted secret store (see core/secrets.py).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JOBHUNTER_",
        env_file=str(PROJECT_ROOT / ".env"),
        extra="ignore",
    )

    # Network -- bound to loopback by default. Never change without intent.
    host: str = "127.0.0.1"
    allow_network: bool = False  # must be set explicitly to bind beyond loopback
    port: int = 8765
    allowed_hosts: list[str] = ["127.0.0.1", "localhost"]

    # Storage
    data_dir: Path = PROJECT_ROOT / "data"
    database_url: str | None = None  # default: sqlite file in data_dir

    # Orchestrator
    worker_concurrency: int = 2
    task_poll_interval_s: float = 1.0
    graceful_stop_timeout_s: float = 30.0
    # Scheduled agents while running (0 disables). Discovery only contacts enabled sources.
    discovery_interval_hours: float = 6.0
    freshness_interval_hours: float = 24.0

    # Uploads
    max_upload_mb: int = 15
    allowed_upload_ext: list[str] = [".pdf", ".docx", ".txt", ".md"]

    # External services
    n8n_url: str = "http://127.0.0.1:5679"  # IP not localhost: avoids slow IPv6 fallback
    ollama_url: str = "http://127.0.0.1:11434"

    # Model routing (provider:model). Overridable in Settings UI.
    model_reasoning: str = "anthropic:claude-sonnet-5-5"
    model_extraction: str = "anthropic:claude-haiku-5-5"
    model_classification: str = "ollama:qwen2.5:3b"
    model_fallbacks: list[str] = ["gemini:gemini-3.8-flash", "ollama:qwen2.5:3b"]

    # Browser automation (Phase 6): your installed Edge/Chrome, separate JobHunter profile in data/
    browser_channel: str = "chrome"  # chrome | msedge (your installed browser)
    browser_headless: bool = False  # visible window: you can watch and take over
    browser_timeout_s: float = 45.0

    # Testing: disables DPAPI and session auth when true
    testing: bool = False

    @property
    def db_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'jobhunter.db').as_posix()}"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"

    @property
    def browser_profile_dir(self) -> Path:
        return self.data_dir / "browser-profile" / self.browser_channel  # never mix two browsers' profiles

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.uploads_dir, self.documents_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
