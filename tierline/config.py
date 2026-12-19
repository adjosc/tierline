"""Settings, read from environment variables or a .env file in the project root."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv is optional
    load_dotenv = None

ROOT = Path(__file__).resolve().parent.parent

if load_dotenv:
    load_dotenv(ROOT / ".env")


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    # LLM provider: "none" (rules only), "anthropic" (Claude API) or "local"
    # (any OpenAI-compatible server such as Ollama or LM Studio).
    llm_provider: str = field(default_factory=lambda: os.getenv("TIERLINE_LLM_PROVIDER", "none").lower())
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: os.getenv("TIERLINE_ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    local_base_url: str = field(default_factory=lambda: os.getenv("TIERLINE_LOCAL_BASE_URL", "http://localhost:11434/v1"))
    local_model: str = field(default_factory=lambda: os.getenv("TIERLINE_LOCAL_MODEL", "llama3.1:8b"))
    llm_timeout_s: float = field(default_factory=lambda: _float("TIERLINE_LLM_TIMEOUT_S", 120))
    llm_retries: int = field(default_factory=lambda: int(_float("TIERLINE_LLM_RETRIES", 2)))
    # Optional shared token. When set, every /api call must send header  X-Tierline-Token: <token>.
    api_token: str = field(default_factory=lambda: os.getenv("TIERLINE_API_TOKEN", ""))

    data_dir: Path = field(default_factory=lambda: Path(os.getenv("TIERLINE_DATA_DIR", ROOT / "data")))
    rules_dir: Path = field(default_factory=lambda: Path(os.getenv("TIERLINE_RULES_DIR", ROOT / "rules")))

    # Quality thresholds (AIAG PPAP / MSA guidance; adjust per customer).
    ppk_accept: float = field(default_factory=lambda: _float("TIERLINE_PPK_ACCEPT", 1.67))
    ppk_min: float = field(default_factory=lambda: _float("TIERLINE_PPK_MIN", 1.33))
    grr_accept_pct: float = field(default_factory=lambda: _float("TIERLINE_GRR_ACCEPT_PCT", 10))
    grr_max_pct: float = field(default_factory=lambda: _float("TIERLINE_GRR_MAX_PCT", 30))
    rpn_action_threshold: float = field(default_factory=lambda: _float("TIERLINE_RPN_ACTION_THRESHOLD", 100))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "tierline.db"

    @property
    def packages_dir(self) -> Path:
        return self.data_dir / "packages"


settings = Settings()
