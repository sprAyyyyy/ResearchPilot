"""Local MCP schemas and validation. Remote descriptions never reach the model."""

import json
from dataclasses import fields, replace
from datetime import datetime
from typing import Literal

from mcp import types
from pydantic import BaseModel, ConfigDict, ValidationError

from ..academic import AcademicProvider, normalize_doi, openalex_id
from ..documents import validate_paper_id
from ..retrieval import EvidenceBackend, evidence_in_scope
from ..schemas import Paper, ResearchRequest, SourceIneligible, SourceIssue
from ..tools import SearchArguments, ToolRegistry, search_fixture_papers

Mode = Literal["synthetic", "academic"]
SEARCH = "search_papers"
GET = "get_paper"
APPROVED = frozenset({SEARCH, GET})
MAX_RESULT_BYTES = 750_000
PAPER_FIELDS = frozenset(field.name for field in fields(Paper))


class WireResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source: Literal["synthetic_fixture", "openalex"]
    papers: tuple[Paper, ...]
    retracted_paper_id: str | None = None


def registry_for(
    provider: AcademicProvider, mode: Mode, *, evidence: EvidenceBackend | None = None,
) -> ToolRegistry:
    """Build locally authorized paper tools and optional host-side evidence retrieval."""
    if getattr(provider, "mode", mode) != mode:
        raise ValueError("Paper provider does not match registry mode")
    return ToolRegistry(fixture_search=None, academic=provider, paper_mode=mode, evidence=evidence)


_FIXTURE_ABSTRACTS = {
    "fixture-1": "In this fictional trial, the sparse setup ranked the target item first.",
    "fixture-2": "In this fictional trial, the dense setup ranked the target item second.",
}


class FixtureProvider:
    async def search_papers(
        self, query: str, year_from: int | None = None, year_to: int | None = None, limit: int = 5,
    ) -> tuple[Paper, ...]:
        papers = await search_fixture_papers(SearchArguments(query, limit, year_from, year_to))
        return tuple(replace(paper, abstract=_FIXTURE_ABSTRACTS.get(paper.paper_id)) for paper in papers)

    async def get_paper(self, paper_id: str) -> Paper:
        validate_paper_id(paper_id, "synthetic")
        fixtures = await self.search_papers("Synthetic", limit=20)
        return next(paper for paper in fixtures if paper.paper_id == paper_id)


def source_for(mode: Mode) -> Literal["synthetic_fixture", "openalex"]:
    return "synthetic_fixture" if mode == "synthetic" else "openalex"


def approved_tools(registry: ToolRegistry) -> list[types.Tool]:
    schema = WireResult.model_json_schema()
    paper_schema = schema["$defs"]["Paper"]
    paper_schema["additionalProperties"] = False
    paper_schema["required"] = list(paper_schema["properties"])
    schema["properties"]["papers"]["maxItems"] = 20
    return [
        types.Tool(
            name=spec["name"], description=spec["description"],
            input_schema=spec["parameters"], output_schema=schema,
            annotations=types.ToolAnnotations(read_only_hint=True, destructive_hint=False),
        )
        for item in registry.specifications if (spec := item["function"])["name"] in APPROVED
    ]


def validate_discovery(reply: types.ListToolsResult, approved: list[types.Tool]) -> None:
    expected = {tool.name: tool for tool in approved}
    seen = set()
    if reply.next_cursor is not None:
        raise ValueError("unexpected pagination")
    for tool in reply.tools:
        local = expected.get(tool.name)
        if local is None:
            continue
        if tool.name in seen or any(
            json.dumps(actual, sort_keys=True) != json.dumps(wanted, sort_keys=True)
            for actual, wanted in (
                (tool.input_schema, local.input_schema), (tool.output_schema, local.output_schema),
            )
        ):
            raise ValueError("incompatible tool schema")
        seen.add(tool.name)
    if seen != expected.keys():
        raise ValueError("required tool missing")


def validate_papers(
    value: object, mode: Mode, *, limit: int = 1, paper_id: str | None = None,
    year_from: int | None = None, year_to: int | None = None,
) -> tuple[Paper, ...]:
    if not isinstance(value, dict) or not isinstance(value.get("papers"), list):
        raise ValueError("invalid structured result")
    rows = value["papers"]
    if len(rows) > limit or any(not isinstance(row, dict) or row.keys() != PAPER_FIELDS for row in rows):
        raise ValueError("invalid paper fields")
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
    if len(payload) > MAX_RESULT_BYTES:
        raise ValueError("oversized structured result")
    try:
        result = WireResult.model_validate_json(payload)
    except ValidationError:
        raise ValueError("invalid paper types") from None
    if result.source != source_for(mode):
        raise ValueError("invalid result source")
    if result.retracted_paper_id is not None:
        validate_paper_id(result.retracted_paper_id, mode)
        if result.papers or result.retracted_paper_id != paper_id:
            raise ValueError("Invalid retraction identity")
        raise SourceIneligible(SourceIssue(result.retracted_paper_id, "retracted"))
    ids = {paper.paper_id for paper in result.papers}
    if len(ids) != len(rows) or (paper_id is not None and ids != {paper_id}):
        raise ValueError("invalid paper identity")
    for paper in result.papers:
        validate_paper_id(paper.paper_id, mode)
        if paper.source != result.source or not evidence_in_scope(paper.year, paper.is_retracted, year_from, year_to):
            raise ValueError("paper escaped source or date scope")
        if paper.year is not None and not 1 <= paper.year <= 9999:
            raise ValueError("invalid publication year")
        if paper.citation_count is not None and paper.citation_count < 0:
            raise ValueError("invalid citation count")
        if mode == "synthetic":
            if (paper.provider, paper.access_level) != ("fixture", "synthetic") or any(
                item is not None for item in (paper.openalex_id, paper.source_url, paper.doi, paper.fetched_at)
            ):
                raise ValueError("invalid synthetic provenance")
        else:
            url = f"https://openalex.org/{openalex_id(paper.paper_id)}"
            access = "abstract" if paper.abstract else "metadata"
            if (
                (paper.provider, paper.access_level) != ("openalex", access)
                or paper.openalex_id != url or paper.source_url != url
                or (paper.doi is not None and normalize_doi(paper.doi) != paper.doi)
                or paper.fetched_at is None or datetime.fromisoformat(paper.fetched_at).utcoffset() is None
            ):
                raise ValueError("invalid OpenAlex provenance")
    return result.papers


WIRE_REQUEST = ResearchRequest("MCP paper lookup", max_papers=20)
