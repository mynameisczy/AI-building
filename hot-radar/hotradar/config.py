"""Runtime configuration, read from environment variables (and an optional .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines; existing environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    openrouter_api_key: str = field(default_factory=lambda: os.environ.get("OPENROUTER_API_KEY", ""))
    openrouter_model: str = field(default_factory=lambda: os.environ.get("OPENROUTER_MODEL", "meta/muse-ember-1.1:free"))
    # Tried in order by OpenRouter when the primary model errors or is rate-limited (comma-separated).
    openrouter_fallbacks: list[str] = field(default_factory=lambda: [m.strip() for m in os.environ.get(
        "OPENROUTER_FALLBACK_MODELS", "nvidia/nemotron-3.5-super-vl:free").split(",") if m.strip()])
    openrouter_base_url: str = field(default_factory=lambda: os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"))
    firecrawl_api_key: str = field(default_factory=lambda: os.environ.get("FIRECRAWL_API_KEY", ""))
    firecrawl_base_url: str = field(default_factory=lambda: os.environ.get("FIRECRAWL_BASE_URL", "https://api.firecrawl.dev/v2"))
    db_path: str = field(default_factory=lambda: os.environ.get("HOTRADAR_DB", str(ROOT / "data" / "hotradar.db")))
    keyword_interval_min: int = field(default_factory=lambda: _int("KEYWORD_INTERVAL_MIN", 30))
    hotspot_interval_min: int = field(default_factory=lambda: _int("HOTSPOT_INTERVAL_MIN", 120))
    search_limit: int = field(default_factory=lambda: _int("SEARCH_LIMIT", 10))
    firecrawl_rpm: int = field(default_factory=lambda: _int("FIRECRAWL_RPM", 8))
    notify_threshold: float = field(default_factory=lambda: _float("NOTIFY_THRESHOLD", 0.7))
    notify_min_importance: int = field(default_factory=lambda: _int("NOTIFY_MIN_IMPORTANCE", 2))
    scheduler_enabled: bool = field(default_factory=lambda: os.environ.get("HOTRADAR_SCHEDULER", "1") != "0")

    @property
    def ai_enabled(self) -> bool:
        return bool(self.openrouter_api_key)


settings = Settings()
