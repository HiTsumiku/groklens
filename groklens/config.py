"""Configuration management for GrokLens."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(dotenv_path: Path) -> None:
    """Load key=value pairs from .env if present without overriding existing env vars."""
    if not dotenv_path.is_file():
        return
    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    llm_base_url: str
    llm_api_key: str
    llm_model: str
    db_path: str
    analyze_rate_limit_per_hour: int
    llm_daily_cap: int
    fetch_timeout_seconds: float
    host: str
    port: int
    log_level: str

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key.strip())


def get_settings() -> Settings:
    """Read current settings from environment (loading .env from cwd if present)."""
    _load_dotenv(Path.cwd() / ".env")
    return Settings(
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.x.ai/v1").rstrip("/") or "https://api.x.ai/v1",
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "grok-4.7").strip() or "grok-4.7",
        db_path=os.getenv("GROKLENS_DB_PATH", "./data/groklens.db").strip() or "./data/groklens.db",
        analyze_rate_limit_per_hour=max(1, _int_env("ANALYZE_RATE_LIMIT_PER_HOUR", 20)),
        llm_daily_cap=max(0, _int_env("LLM_DAILY_CAP", 200)),
        fetch_timeout_seconds=15.0,
        host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_int_env("PORT", 8000),
        log_level=os.getenv("LOG_LEVEL", "info").strip() or "info",
    )
