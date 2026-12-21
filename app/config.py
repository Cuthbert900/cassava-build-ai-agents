"""Service configuration, read from environment variables (or a .env file)."""
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


def _load_dotenv(path: str = ".env") -> None:
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _list(name: str, default: str) -> tuple:
    return tuple(x.strip() for x in os.getenv(name, default).split(",") if x.strip())


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # Keys for the Cassava Build platform backend (moderate + report endpoints).
    @property
    def api_keys(self) -> tuple:
        return _list("MODERATION_API_KEYS", "dev-key")

    # Keys for the moderator tools (review queue, resolve, stats). Keep separate.
    @property
    def moderator_api_keys(self) -> tuple:
        return _list("MODERATOR_API_KEYS", "dev-moderator-key")

    # Policy reasoner. Any OpenAI-compatible /v1/chat/completions server works
    # (vLLM, Ollama, Groq, NVIDIA NIM). "mock" = keyword stand-in for local testing.
    llm_backend: str = os.getenv("LLM_BACKEND", "mock")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "http://localhost:8000/v1")
    llm_api_key: str = os.getenv("LLM_API_KEY", "not-needed")
    llm_model: str = os.getenv("LLM_MODEL", "openai/gpt-oss-safeguard-20b")
    llm_reasoning_effort: str = os.getenv("LLM_REASONING_EFFORT", "low")
    llm_timeout_s: float = float(os.getenv("LLM_TIMEOUT_S", "8"))

    # Gemini fallback configuration
    gemini_api_key: Optional[str] = os.getenv("GEMINI_API_KEY") or None
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")

    # Observability & Production Infrastructure
    langchain_tracing_v2: bool = _bool("LANGCHAIN_TRACING_V2", False)
    langchain_api_key: Optional[str] = os.getenv("LANGCHAIN_API_KEY") or None
    redis_url: Optional[str] = os.getenv("REDIS_URL") or None

    # AUTO_BLOCK controls whether the agent may remove content without a human:
    #   off   -> never; everything flagged goes to Under Review (AG-01-R05, default)
    #   rules -> only exact rule matches (e.g. known scam phrases) are removed
    #   all   -> rules + high-confidence model verdicts are removed
    auto_block: str = os.getenv("AUTO_BLOCK", "off")
    block_threshold: float = float(os.getenv("BLOCK_THRESHOLD", "0.85"))
    review_threshold: float = float(os.getenv("REVIEW_THRESHOLD", "0.5"))
    high_priority_threshold: float = float(os.getenv("HIGH_PRIORITY_THRESHOLD", "0.85"))
    on_llm_failure: str = os.getenv("ON_LLM_FAILURE", "review")  # review | allow
    # Review-queue triage, Community Guidelines v2.0 Table 7.1.
    # P0 critical safety: these categories, or these rule IDs from the rules file or the model.
    critical_categories: tuple = field(default_factory=lambda: _list("CRITICAL_CATEGORIES", "violence"))
    critical_rule_ids: tuple = field(default_factory=lambda: _list(
        "CRITICAL_RULE_IDS",
        "VI-THREAT,VI-SH,SX-MINOR,SX-NCII,SC-PHISH,OT-MAL,"
        "RULE-CSAM-001,RULE-SP-002,RULE-MC-001,RULE-MC-002,RULE-SH-001,RULE-VT-001,RULE-EXT-001"))
    # P1 high-risk harm.
    urgent_categories: tuple = field(default_factory=lambda: _list(
        "URGENT_CATEGORIES", "hate,sexual_content,harassment,scam,impersonation,misinformation,other"))

    policy_path: str = os.getenv("POLICY_PATH", "policy/community_guidelines.md")
    rules_path: str = os.getenv("RULES_PATH", "policy/rules.yaml")
    group_policies_dir: str = os.getenv("GROUP_POLICIES_DIR", "policy/groups")
    db_path: str = os.getenv("DB_PATH", "data/moderation.db")
    store_content: bool = _bool("STORE_CONTENT", True)
    max_text_chars: int = int(os.getenv("MAX_TEXT_CHARS", "8000"))
    # Platform webhook for human review and appeal outcomes. With a secret set,
    # each request carries X-Cassava-Signature: sha256=<HMAC of the body>.
    webhook_url: Optional[str] = os.getenv("WEBHOOK_URL") or None
    webhook_secret: Optional[str] = os.getenv("WEBHOOK_SECRET") or None
    # Per-user requests per minute on /v1/moderate and /v1/reports.
    rate_limit_rpm: int = int(os.getenv("RATE_LIMIT_RPM", "120"))

    # Community Guidelines, "How we enforce" and "Appeals".
    appeal_window_days: int = int(os.getenv("APPEAL_WINDOW_DAYS", "30"))
    strike_active_days: int = int(os.getenv("STRIKE_ACTIVE_DAYS", "90"))


settings = Settings()
