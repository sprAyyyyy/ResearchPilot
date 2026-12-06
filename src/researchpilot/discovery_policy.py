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
_SIMPLE_ORIGIN = re.compile(
    r"(?:which (?:original |first )?(?:paper|publication|article|work) (?:first )?(?:introduced|proposed|described)"
    r"|who (?:first )?(?:introduced|proposed|developed|invented)) [\w -]+[?.]?", re.I,
)
_SIMPLE_COMPARISON = re.compile(r"compare ([\w -]+?) (?:and|versus|vs\.?) ([\w -]+?)[?.]?", re.I)
_QUALIFIER = re.compile(
    r"\b(?:and|or|also|with|by|using|including|based|regarding|in|on|for|of|their|"
    r"citations?|bibliometr\w*|cite\w*|impact|history|formula|metrics?|counts?)\b", re.I,
)
_CITATION_EXPANSION = re.compile(r"count (?:the )?citations[?.]?", re.I)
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
    question = question.strip()
    simple_origin = _SIMPLE_ORIGIN.fullmatch(question)
    if simple_origin or _ORIGIN.search(question):
        kind: IntentKind = "original_publication"
    elif _COMPARE.search(question) or re.search(r"\bhow do .+ and .+ (?:score|work|perform)\b", question, re.I):
        kind = "method_comparison"
    else:
        kind = "literature_synthesis"

    # Optimize only clearly single-part requests. Keep the verbatim question as
    # a required objective even when the planner omits or paraphrases a clause.
    if simple_origin and not _QUALIFIER.search(question):
        return ResearchIntent(kind, (question,), proposed)

    comparison = _SIMPLE_COMPARISON.fullmatch(question)
    auxiliary = ()
    if comparison and not any(_QUALIFIER.search(part) for part in comparison.groups()):
        auxiliary = tuple(text for text in proposed if _CITATION_EXPANSION.fullmatch(text.strip()))
    core = tuple(text for text in proposed if text not in auxiliary and text.strip().casefold() != question.casefold())
    return ResearchIntent(kind, (*core, question), auxiliary)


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

    Use this as a ranking signal. The verifier assesses the exact claim against
    the evidence regardless of the wording used in the excerpt.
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


@dataclass(frozen=True, slots=True)
class SearchPosition:
    """One normalized tool result position, before graph admission filters."""

    dispatch: int
    query_sha256: str
    strategy: str
    year_from: int | None
    year_to: int | None
    normalized_tool_position: int
    paper_id: str

    @property
    def order(self) -> tuple[int, int, str]:
        return self.normalized_tool_position, self.dispatch, self.paper_id


def protected_candidate(papers: list[Paper], positions: dict[str, SearchPosition], question: str) -> str | None:
    topic = terms(question)
    if not topic:
        return None
    eligible = []
    for paper in papers:
        position = positions.get(paper.paper_id)
        if position is None or position.normalized_tool_position > 3:
            continue
        title = terms(paper.title or "")
        if topic & title and topic <= title | terms(paper.abstract or "") and source_kind(paper) not in (
            "generated_content_signal", "secondary_review_signal",
        ):
            eligible.append(position)
    return min(eligible, key=lambda position: position.order).paper_id if eligible else None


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
