"""Load Phase 0 settings from environment variables."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from os import environ


@dataclass(frozen=True, slots=True)
class Settings:
    """Configuration for future integrations and run limits."""

    llm_provider: str | None
    llm_model: str | None
    openai_api_key: str | None = field(repr=False)
    openalex_api_key: str | None = field(repr=False)
    allow_cloud_private_input: bool
    max_model_calls: int
    max_tool_calls: int
    max_research_retries: int
    run_timeout_seconds: int
    academic_cache_ttl_seconds: int = 86_400


def load_settings(environment: Mapping[str, str] | None = None) -> Settings:
    """Read process environment on demand or a supplied mapping for offline use."""
    values = environ if environment is None else environment
    allow_private_input = values.get("ALLOW_CLOUD_PRIVATE_INPUT", "false").strip().lower()
    if allow_private_input not in {"true", "false"}:
        raise ValueError("ALLOW_CLOUD_PRIVATE_INPUT must be true or false")

    return Settings(
        llm_provider=values.get("LLM_PROVIDER", "").strip() or None,
        llm_model=values.get("LLM_MODEL", "").strip() or None,
        openai_api_key=values.get("OPENAI_API_KEY", "").strip() or None,
        openalex_api_key=values.get("OPENALEX_API_KEY", "").strip() or None,
        allow_cloud_private_input=allow_private_input == "true",
        max_model_calls=_read_limit(values, "MAX_MODEL_CALLS", 8, minimum=1),
        max_tool_calls=_read_limit(values, "MAX_TOOL_CALLS", 12, minimum=1),
        max_research_retries=_read_limit(values, "MAX_RESEARCH_RETRIES", 2, minimum=0),
        run_timeout_seconds=_read_limit(values, "RUN_TIMEOUT_SECONDS", 180, minimum=1),
        academic_cache_ttl_seconds=_read_limit(values, "ACADEMIC_CACHE_TTL_SECONDS", 86_400, minimum=0),
    )


def _read_limit(values: Mapping[str, str], name: str, default: int, *, minimum: int) -> int:
    try:
        limit = int(values.get(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None
    if limit < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return limit
