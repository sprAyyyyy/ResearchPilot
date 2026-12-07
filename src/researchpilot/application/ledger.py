"""Deterministic checks on the application acceptance boundary."""

from typing import get_args

from ..config import Settings
from ..documents import validate_paper_id
from ..research_graph import MAX_CANDIDATES, MAX_RESEARCH_ROUNDS, MAX_SELECTED, ResearchRun
from ..research_report import Assessment, AssessmentSource, ResearchReport, Termination
from ..retrieval import ChromaEvidenceStore, evidence_in_scope
from ..schemas import ResearchRequest, validate_text


class InvalidReport(ValueError):
    """The run cannot be published with its current ledger."""


def _unique(keys):
    unique = set(keys)
    if len(unique) != len(keys):
        raise InvalidReport("duplicate_id")
    return unique


def verify_report(report: ResearchReport, request: ResearchRequest, store: ChromaEvidenceStore | None) -> None:
    if (
        report.question != request.question or report.assessment_source not in get_args(AssessmentSource)
        or report.termination not in get_args(Termination)
    ):
        raise InvalidReport("invalid_identity")
    objectives = tuple(item.id for item in report.plan)
    mixed = store is not None and store.corpus == "academic" and store.full_text_enabled
    minimum, maximum = (1, 5) if mixed else (2, 4)
    if objectives and (not minimum <= len(objectives) <= maximum or objectives != tuple(
        f"q{index}" for index in range(1, len(objectives) + 1)
    )):
        raise InvalidReport("invalid_plan")
    if mixed and objectives and report.plan[-1].objective != request.question:
        raise InvalidReport("invalid_plan")
    for item in report.plan:
        validate_text(item.objective, "Objective", 400)
    _unique(tuple(item.objective.strip().casefold() for item in report.plan))

    quarantined = _unique(tuple(item.paper_id for item in report.source_issues))
    for issue in report.source_issues:
        if store is None or issue.status not in ("retracted", "out_of_scope", "freshness_unverified"):
            raise InvalidReport("invalid_source_issue")
        validate_paper_id(issue.paper_id, store.corpus)
    evidence_ids = _unique(tuple(item.evidence_id for item in report.evidence))
    _unique(tuple(item.chunk_id for item in report.evidence))
    _unique(tuple((item.paper_id, item.access_level) for item in report.references))
    references = {(item.paper_id, item.access_level): item for item in report.references}
    if references.keys() != {(item.paper_id, item.access_level) for item in report.evidence}:
        raise InvalidReport("reference_membership")
    for ref in references.values():
        if store is None or not store.validate_source_title(ref.paper_id, ref.title):
            raise InvalidReport("invalid_reference_title")
    for item in report.evidence:
        ref = references[item.paper_id, item.access_level]
        if (
            store is None or item.paper_id in quarantined
            or not evidence_in_scope(item.year, item.is_retracted, request.year_from, request.year_to)
            or (ref.year, ref.doi, ref.source_url, ref.access_level)
            != (item.year, item.doi, item.source_url, item.access_level)
            or not store.validate_evidence(item)
        ):
            raise InvalidReport("invalid_evidence")

    _unique(tuple(item.claim_id for item in report.findings))
    supported, conflicts = set(), set()
    for claim in report.findings:
        validate_text(claim.text, "Claim", 2000)
        cited = _unique(claim.evidence_ids)
        if claim.subquestion_id not in objectives or claim.assessment not in get_args(Assessment):
            raise InvalidReport("invalid_claim")
        if not cited <= evidence_ids or (claim.assessment == "supported" and not cited):
            raise InvalidReport("invalid_citation")
        if claim.assessment == "supported":
            supported.add(claim.subquestion_id)
        elif claim.assessment == "conflicting":
            conflicts.add(claim.subquestion_id)

    missing = tuple(key for key in objectives if key not in supported or key in conflicts)
    sufficient = report.termination == "sufficient"
    expected = "complete" if sufficient else "partial" if report.evidence or report.termination in (
        "search_limit", "model_limit", "tool_limit",
    ) else "failed"
    if report.missing_subquestions != missing or report.status != expected or (
        sufficient and (missing or not objectives)
    ):
        raise InvalidReport("invalid_completion")
    # Also reject malformed Unicode and JSON values in ancillary metadata.
    report.to_json().encode("utf-8")

def verify_run_metrics(run: ResearchRun, request: ResearchRequest, settings: Settings, service_ms: float) -> None:
    usage = run.report.usage
    counters = (
        (usage.model_calls, settings.max_model_calls),
        (usage.tool_calls, settings.max_tool_calls),
        (usage.additional_search_rounds, min(settings.max_research_retries, MAX_RESEARCH_ROUNDS)),
        (run.candidate_count, MAX_CANDIDATES),
        (run.selected_count, min(MAX_SELECTED, request.max_papers)),
    )
    if any(type(value) is not int or not 0 <= value <= limit for value, limit in counters):
        raise InvalidReport("invalid_run_counters")
    evidence_sources = {item.paper_id for item in run.report.evidence}
    reference_sources = {item.paper_id for item in run.report.references}
    if not max(len(reference_sources), len(evidence_sources)) <= run.selected_count <= run.candidate_count:
        raise InvalidReport("inconsistent_source_counts")
    if any(
        type(elapsed) not in (int, float) or not 0 <= elapsed < float("inf")
        for elapsed in (run.elapsed_ms, service_ms)
    ) or service_ms < run.elapsed_ms:
        raise InvalidReport("invalid_run_timings")
