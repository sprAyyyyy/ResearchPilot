"""Deterministic development policy for evidence-first scientific discovery."""

import re
from dataclasses import dataclass
from typing import Literal
from unicodedata import category

from .schemas import Paper

IntentKind = Literal["original_publication", "method_comparison", "literature_synthesis"]
_ORIGIN = re.compile(
    r"\b(?:original (?:paper|publication|article|work)|first (?:paper|publication|article|introduced|proposed|described)"
    r"|who (?:first )?(?:introduced|proposed|developed|invented)|earliest (?:paper|publication))\b", re.I,
)
_COMPARE = re.compile(r"\b(?:compare|comparison|versus|vs\.?|differ(?:ence|s|ent)?)\b", re.I)
_CONTRIBUTION = re.compile(r"\bwe (?:first )?(?:introduce|propose|present|develop|describe a new)\b", re.I)
_APPLICATION = re.compile(r"\b(?:we (?:use|apply|evaluate|benchmark|adopt)|using|based on|application of)\b", re.I)
_GENERATED = re.compile(r"\b(?:autonomously generated|automatically generated|autonomous synthesis report|ai-generated)\b", re.I)
_SECONDARY = re.compile(r"\b(?:systematic review|literature review|meta-analysis|a survey of)\b", re.I)
_AUXILIARY = re.compile(r"^(?:count (?:the )?citations|trace citation history|collect citation context|list later reuses)\b", re.I)
_STOP = set("which what who when where how original first paper work article publication introduced proposed "
            "developed earliest describe described compare comparison versus difference between from with that this "
            "have has about method methods scientific study studies their they does and the for was were".split())


def terms(text: str) -> set[str]:
    return {word for word in re.findall(r"[^\W_]+", text.casefold()) if len(word) >= 2 and word not in _STOP}


@dataclass(frozen=True, slots=True)
class ResearchIntent:
    kind: IntentKind
    core: tuple[str, ...]
    auxiliary: tuple[str, ...] = ()


def research_intent(question: str, proposed: tuple[str, ...]) -> ResearchIntent:
    if _ORIGIN.search(question):
        return ResearchIntent("original_publication", (question.strip(),), proposed)
    kind: IntentKind = (
        "method_comparison" if _COMPARE.search(question) or
        re.search(r"\bhow do .+ and .+ (?:score|work|perform)\b", question, re.I) else "literature_synthesis"
    )
    auxiliary = tuple(text for text in proposed if _AUXILIARY.search(text))
    return ResearchIntent(kind, tuple(text for text in proposed if text not in auxiliary) or (question.strip(),), auxiliary)


def source_kind(paper: Paper) -> str:
    title, abstract = paper.title or "", paper.abstract or ""
    if _GENERATED.search(title) or _GENERATED.search(abstract):
        return "generated_content_signal"
    if _SECONDARY.search(title):
        return "secondary_review_signal"
    if (paper.doi or "").startswith(("10.48550/arxiv.", "10.1101/", "10.21203/", "10.5281/zenodo.")):
        return "preprint_or_repository_signal"
    return "unverified"


def contribution_signal(excerpt: str, topic: set[str]) -> bool:
    """Look for a contribution linked to the requested topic in the recorded text.

    This is a conservative suitability signal, not an attestation of priority.
    The verifier still has to assess the exact claim against the evidence.
    """
    for match in _CONTRIBUTION.finditer(excerpt):
        phrase = re.split(r"[.!?;]|\b(?:using|based on|which uses|built on|to apply)\b",
                          excerpt[match.end():match.end() + 140], maxsplit=1, flags=re.I)[0]
        if topic and topic <= terms(phrase):
            return True
    return False


def ranking_signals(paper: Paper, question: str, objectives: tuple[str, ...], intent: ResearchIntent) -> dict:
    title, abstract = terms(paper.title or ""), terms(paper.abstract or "")
    topic = terms(question)
    coverage = tuple(len(words & (title | abstract)) / len(words)
                     for text in objectives if (words := terms(text)))
    kind = source_kind(paper)
    return {
        "title_hits": len(title & topic), "abstract_hits": len(abstract & topic),
        "objective_coverage": tuple(round(value, 3) for value in coverage),
        "contribution": intent.kind == "original_publication" and contribution_signal(paper.abstract or "", topic),
        "application": bool(_APPLICATION.search(paper.abstract or "")),
        "bibliographic_metadata": bool(paper.title and paper.authors and paper.year),
        "source_kind_signal": kind,
    }


def candidate_rank(signals: dict, intent: ResearchIntent, paper: Paper, covered: set[int]) -> tuple:
    coverage = signals["objective_coverage"]
    title, abstract = signals["title_hits"], signals["abstract_hits"]
    kind = signals["source_kind_signal"]
    quality = (kind == "generated_content_signal", kind == "secondary_review_signal")
    if intent.kind == "original_publication":
        # Chronology breaks only otherwise equivalent topical, contribution and metadata signals.
        return (*quality, -int(signals["contribution"]), -title, signals["application"], -abstract,
                -int(signals["bibliographic_metadata"]), paper.year or 10_000, paper.paper_id)
    gain = sum(value for i, value in enumerate(coverage) if i not in covered)
    balance = min(coverage, default=0) if intent.kind == "method_comparison" else 0
    return (quality[0], -gain, -balance, -title, -abstract, -sum(coverage),
            -int(signals["bibliographic_metadata"]), paper.paper_id)


def trace_text(value: str | None, maximum: int) -> str | None:
    if not value:
        return None
    return " ".join("".join(char if not category(char).startswith("C") else " " for char in value).split())[:maximum]


def bibliographic_trace(paper: Paper) -> dict:
    return {
        "paper_id": paper.paper_id, "title": trace_text(paper.title, 240), "year": paper.year,
        "doi": trace_text(paper.doi, 160), "authors": tuple(trace_text(a, 100) for a in paper.authors[:6]),
        "access_level": paper.access_level, "has_abstract": bool(paper.abstract and paper.abstract.strip()),
        "source_kind_signal": source_kind(paper),
    }
