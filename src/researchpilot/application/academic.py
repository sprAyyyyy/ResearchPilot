"""Operator-owned academic configuration and conservative request accounting."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from ..config import Settings
from ..providers import ProviderError

APPROVED_MODEL = "gpt-5.4-mini-2026-03-17"
PRICING_URL = "https://developers.openai.com/api/docs/models/gpt-5.4-mini"
QUOTA_URL = "https://docs.openalex.org/how-to-use-the-api/rate-limits-and-authentication"


class AcademicUnavailable(Exception):
    """A safe, public academic prerequisite error."""


@dataclass(frozen=True, slots=True)
class Price:
    model: str
    input_per_million: Decimal
    output_per_million: Decimal
    verified_on: date
    source: str = PRICING_URL

    def cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (input_tokens * self.input_per_million + output_tokens * self.output_per_million) / 1_000_000


@dataclass(frozen=True, slots=True)
class LiveApproval:
    provider: str
    model: str
    questions: frozenset[str]
    max_runs: int
    attempts_per_run: int
    input_bytes: int
    input_token_bound: int
    output_tokens: int
    budget_usd: Decimal
    price: Price | None
    openalex_quota_verified_on: date | None
    openalex_requests_per_run: int


class AcademicAccess:
    """One grant per operator/service lifetime. Reservations are never refunded."""

    def __init__(self, approval: LiveApproval, settings: Settings, cache_dir: Path) -> None:
        self.approval = approval
        self.settings = settings
        self.cache_dir = cache_dir
        self._runs = 0
        self._reserved = Decimal(0)
        self._suspended = False

    def reserve(self, question: str) -> "ModelMeter":
        if self._suspended:
            raise AcademicUnavailable("academic_approval_suspended")
        grant = self.approval
        price = grant.price
        if price is None or price.model != grant.model or price.source != PRICING_URL or not (
            date.min < price.verified_on <= date.today()
            and all(rate.is_finite() and rate > 0 for rate in (price.input_per_million, price.output_per_million))
        ):
            raise AcademicUnavailable("academic_price_unknown")
        if (
            grant.provider != "openai" or grant.model != APPROVED_MODEL or grant.model != self.settings.llm_model
            or self.settings.llm_provider != grant.provider or question not in grant.questions
            or not 1 <= grant.max_runs or not 1 <= grant.attempts_per_run <= 32
            or not 1 <= grant.input_bytes <= 262_144
            or grant.input_token_bound < grant.input_bytes + 2048
            or not 1 <= grant.output_tokens <= 16_384
            or grant.openalex_quota_verified_on is None
            or not date.min < grant.openalex_quota_verified_on <= date.today()
            or grant.openalex_requests_per_run < 4 * self.settings.max_tool_calls
        ):
            raise AcademicUnavailable("academic_authorization_invalid")
        if not self.settings.openai_api_key or not self.settings.openalex_api_key:
            raise AcademicUnavailable("academic_credentials_required")
        reserve = price.cost(grant.input_token_bound, grant.output_tokens) * grant.attempts_per_run
        if not grant.budget_usd.is_finite() or self._reserved + reserve > grant.budget_usd:
            raise AcademicUnavailable("academic_budget_insufficient")
        if self._runs >= grant.max_runs:
            raise AcademicUnavailable("academic_run_limit")
        self._reserved += reserve
        self._runs += 1
        return ModelMeter(grant, price, self.suspend)

    def suspend(self) -> None:
        self._suspended = True


class ModelMeter:
    def __init__(self, grant: LiveApproval, price: Price, suspend: Callable[[], None] | None = None) -> None:
        self.grant = grant
        self.price = price
        self.attempts = 0
        self.reported_attempts = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.bound_exceeded = False
        self._suspend = suspend

    def before_request(self) -> None:
        if self.bound_exceeded or self.attempts >= self.grant.attempts_per_run:
            raise ProviderError("Model authorization limit")
        self.attempts += 1

    def observe_usage(self, usage: object) -> None:
        if not isinstance(usage, dict):
            return
        counts = tuple(usage.get(key) for key in ("prompt_tokens", "completion_tokens", "total_tokens"))
        if any(type(value) is not int or not 0 <= value <= 2**53 for value in counts):
            return
        prompt, completion, total = counts
        if total != prompt + completion:
            return
        self.reported_attempts += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        if prompt > self.grant.input_token_bound or completion > self.grant.output_tokens:
            self.bound_exceeded = True
            if self._suspend:
                self._suspend()
            raise ProviderError("Reported model usage exceeded authorization bound")

    def summary(self) -> dict:
        unknown = self.attempts - self.reported_attempts
        reported = self.price.cost(self.prompt_tokens, self.completion_tokens)
        conservative = (
            reported + unknown * self.price.cost(self.grant.input_token_bound, self.grant.output_tokens)
        )
        return {
            "provider": "openai", "model": self.grant.model,
            "provider_attempts": self.attempts, "attempts_with_usage": self.reported_attempts,
            "reported_input_tokens": self.prompt_tokens if self.reported_attempts else None,
            "reported_output_tokens": self.completion_tokens if self.reported_attempts else None,
            "estimated_usd": str(conservative),
            "cost_basis": "Uncached token rates; missing usage charged at the authorized per-attempt estimate.",
            "price_source": self.price.source, "price_verified_on": self.price.verified_on.isoformat(),
            "actual_billed_usd": None,
        }
