"""Typed outputs for the local research workflow."""

import json
from dataclasses import asdict, dataclass
from typing import Literal

from .documents import stable_id
from .retrieval import Evidence
from .schemas import AcademicFatalCode, SourceIssue
from .tools import SearchArguments

AssessmentSource = Literal["scripted", "model", "manual"]
Assessment = Literal["supported", "insufficient", "conflicting"]
Termination = Literal[
    "sufficient", "search_limit", "model_limit", "tool_limit", "deadline",
    AcademicFatalCode, "provider_error", "invalid_plan", "invalid_assessment", "duplicate_call_id", "recursion_limit",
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

    @property
    def claim_id(self) -> str:
        return stable_id("claim", self.subquestion_id, self.text)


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
    source_issues: tuple[SourceIssue, ...] = ()
    execution: dict | None = None

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, allow_nan=False)

    def to_dict(self) -> dict:
        payload = asdict(self)
        for row in payload["evidence"]:
            if row["pdf"] is None:
                del row["pdf"]
        if self.execution is None:
            del payload["execution"]
        for row, claim in zip(payload["findings"], self.findings, strict=True):
            row["claim_id"] = claim.claim_id
        return payload

    def render(self) -> str:
        quarantined = {issue.paper_id for issue in self.source_issues}
        ledger = {item.evidence_id: item for item in self.evidence if item.paper_id not in quarantined}
        sources = {(item.paper_id, item.access_level) for item in ledger.values()}
        lines = [
            _one_line(self.question),
            f"Status: {self.status} ({self.termination})",
            f"Assessment source: {self.assessment_source}",
        ]
        if self.assessment_source == "scripted":
            lines.append("Scripted judgments are illustrative and do not establish scientific support.")
        lines.extend(("", "Findings"))
        for claim in self.findings:
            ids = tuple(dict.fromkeys(key for key in claim.evidence_ids if key in ledger))
            status = claim.assessment
            if status == "supported" and (not ids or not set(claim.evidence_ids).issubset(ledger)):
                status = "insufficient"
            lines.append(f"- [{status}] {claim.subquestion_id} {_one_line(claim.text)}")
            lines.append("  Evidence: " + (", ".join(ids) if ids else "none"))
        if not self.findings:
            lines.append("- None")
        lines.extend(("", "Verified evidence"))
        for item in ledger.values():
            lines.append(f"- {item.evidence_id} — {item.paper_id} ({_access_label(item.access_level)})")
            if item.pdf:
                lines.append(f"  PDF {item.pdf.pdf_sha256}, physical page {item.pdf.physical_page}, "
                             f"characters [{item.start}, {item.end}), document {item.document_id}")
                lines.append(f"  Excerpt: {_one_line(item.excerpt)}")
        if not ledger:
            lines.append("- None")
        lines.extend(("", "References"))
        for ref in self.references:
            if (ref.paper_id, ref.access_level) in sources:
                title = _one_line(ref.title) if ref.title is not None else ref.paper_id
                year = str(ref.year) if ref.year is not None else "year unknown"
                identity = " · ".join(item for item in (ref.doi, ref.source_url) if item)
                suffix = f" · {_one_line(identity)}" if identity else ""
                lines.append(f"- {ref.paper_id} — {title} ({year}, {_access_label(ref.access_level)}){suffix}")
        if lines[-1] == "References":
            lines.append("- None")
        lines.extend(("", "Missing subquestions: " + (", ".join(self.missing_subquestions) or "none")))
        if self.source_issues:
            lines.append("Quarantined sources")
            labels = {
                "retracted": "confirmed retraction",
                "out_of_scope": "out of scope",
                "freshness_unverified": "freshness unverified",
            }
            lines.extend(f"- {item.paper_id} — {labels[item.status]}" for item in self.source_issues)
        lines.extend(("", "Limitations"))
        lines.extend(f"- {_one_line(item)}" for item in self.limitations)
        lines.append(
            f"Usage: {self.usage.model_calls} model calls, {self.usage.tool_calls} tool calls, "
            f"{self.usage.additional_search_rounds} additional search rounds"
        )
        return "\n".join(lines)


def _access_label(access: str) -> str:
    return {"synthetic": "synthetic data", "abstract": "abstract only", "metadata": "metadata only"}.get(access, access)


def _one_line(text: str) -> str:
    return " ".join(text.splitlines())
