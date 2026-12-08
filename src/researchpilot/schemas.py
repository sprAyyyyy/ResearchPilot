"""Typed contracts shared by the agent, tools, and model adapters."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import get_args, TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .retrieval import RetrievalResult


def validate_text(value: object, label: str, limit: int) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{label} must contain 1 to {limit} characters")


def validate_filters(year_from: int | None, year_to: int | None, limit: int) -> None:
    for year in (year_from, year_to):
        if year is not None and (type(year) is not int or not 1000 <= year <= 2100):
            raise ValueError("Year must be an integer between 1000 and 2100")
    if year_from is not None and year_to is not None and year_from > year_to:
        raise ValueError("Start year must be at most end year")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Paper limit must be an integer between 1 and 20")


@dataclass(frozen=True, slots=True)
class ResearchRequest:
    question: str
    year_from: int | None = None
    year_to: int | None = None
    max_papers: int = 5

    def __post_init__(self) -> None:
        validate_text(self.question, "Question", 1000)
        validate_filters(self.year_from, self.year_to, self.max_papers)


@dataclass(frozen=True, slots=True)
class Paper:
    paper_id: str
    title: str | None
    authors: tuple[str, ...]
    year: int | None
    doi: str | None = None
    source_url: str | None = None
    source: Literal["synthetic_fixture", "openalex"] = "synthetic_fixture"
    openalex_id: str | None = None
    abstract: str | None = None
    citation_count: int | None = None
    provider: Literal["fixture", "openalex"] = "fixture"
    is_open_access: bool | None = None
    open_access_status: str | None = None
    is_retracted: bool | None = None
    access_level: Literal["synthetic", "metadata", "abstract", "full_text"] = "synthetic"
    fetched_at: str | None = None
    license: str | None = None

    def as_observation(self) -> dict:
        record = asdict(self)
        if self.license is None:
            del record["license"]
        return record


@dataclass(frozen=True, slots=True)
class ToolCall:
    call_id: str
    name: str
    arguments: str


SourceStatus = Literal["retracted", "out_of_scope", "freshness_unverified"]


@dataclass(frozen=True, slots=True)
class SourceIssue:
    paper_id: str
    status: SourceStatus


class SourceIneligible(Exception):
    """Validated ineligibility without exposing paper content."""

    def __init__(self, issue: SourceIssue) -> None:
        super().__init__(issue.status)
        self.issue = issue


AcademicFatalCode = Literal[
    "academic_authentication_failed", "academic_free_quota_exhausted",
    "academic_quota_unverified", "academic_paid_usage_risk",
]
ACADEMIC_FATAL_CODES = frozenset(get_args(AcademicFatalCode))


class FatalAcademicError(Exception):
    def __init__(self, code: AcademicFatalCode, diagnostic: str | None = None) -> None:
        if code not in ACADEMIC_FATAL_CODES:
            raise ValueError("Invalid fatal academic code")
        self.code = code
        super().__init__(diagnostic or code)


ToolError = Literal["unknown_tool", "invalid_arguments", "tool_failure", AcademicFatalCode]


@dataclass(frozen=True, slots=True)
class RetrievalEligibility:
    selection_limit: int
    candidate_paper_ids: tuple[str, ...] = ()
    eligible_paper_ids: tuple[str, ...] = ()
    unavailable_paper_ids: tuple[str, ...] = ()
    quarantined_paper_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ArgumentRecovery:
    category: Literal["unindexed_or_unselected_id"]
    field: Literal["paper_ids"]
    allowed_paper_ids: tuple[str, ...]
    min_items: int
    max_items: int
    retrieval_executed: bool = False
    remaining_corrections: int = 1
    instruction: str = "The previous retrieval was not executed. Submit a corrected retrieval using only these IDs."


@dataclass(frozen=True, slots=True)
class ToolResult:
    call_id: str
    papers: tuple[Paper, ...] = ()
    error: ToolError | None = None
    source: Literal["synthetic_fixture", "openalex"] | None = None
    retrieval: RetrievalResult | None = None
    source_issue: SourceIssue | None = None
    retrieval_eligibility: RetrievalEligibility | None = None
    argument_recovery: ArgumentRecovery | None = None


@dataclass(frozen=True, slots=True)
class ModelReply:
    answer: str | None = None
    calls: tuple[ToolCall, ...] = ()


@dataclass(frozen=True, slots=True)
class InvestigationContext:
    objectives: tuple[tuple[str, str], ...]
    missing_subquestions: tuple[str, ...]
    retrieval_eligibility: RetrievalEligibility | None = None


Message = ResearchRequest | InvestigationContext | ModelReply | ToolResult
