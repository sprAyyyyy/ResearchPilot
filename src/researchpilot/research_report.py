"""Typed outputs for the local research workflow."""

import json
from dataclasses import asdict, dataclass
from typing import Literal

from .retrieval import Evidence
from .tools import SearchArguments

AssessmentSource = Literal["scripted", "model", "manual"]
Assessment = Literal["supported", "insufficient", "conflicting"]
Termination = Literal[
    "sufficient", "search_limit", "model_limit", "tool_limit", "deadline",
    "provider_error", "invalid_plan", "invalid_assessment", "duplicate_call_id", "recursion_limit",
]


@dataclass(frozen=True, slots=True)
class Subquestion:
    id: str
    objective: str


@dataclass(frozen=True, slots=True)
class Claim:
    subquestion_id: str
    text: str
    evidence_ids: tuple[str, ...]
    assessment: Assessment


@dataclass(frozen=True, slots=True)
class Reference:
    paper_id: str
    title: str | None
    year: int | None
    doi: str | None
    source_url: str | None
    access_level: str


@dataclass(frozen=True, slots=True)
class Usage:
    model_calls: int
    tool_calls: int
    additional_search_rounds: int


@dataclass(frozen=True, slots=True)
class ResearchReport:
    question: str
    status: Literal["complete", "partial", "failed"]
    plan: tuple[Subquestion, ...]
    findings: tuple[Claim, ...]
    assessment_source: AssessmentSource
    evidence: tuple[Evidence, ...]
    references: tuple[Reference, ...]
    missing_subquestions: tuple[str, ...]
    limitations: tuple[str, ...]
    search_history: tuple[SearchArguments, ...]
    usage: Usage
    termination: Termination

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True, allow_nan=False)

    def render(self) -> str:
        lines = [self.question, f"Status: {self.status} ({self.termination})"]
        lines.extend(f"- [{claim.assessment}] {claim.text}" for claim in self.findings)
        lines.extend(f"- {limitation}" for limitation in self.limitations)
        return "\n".join(lines)
