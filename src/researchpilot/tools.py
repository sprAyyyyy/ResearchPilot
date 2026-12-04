"""Allowlisted academic tools and the synthetic fixture search."""

import json
from copy import deepcopy
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .academic import AcademicProvider, openalex_id
from .schemas import Paper, ResearchRequest, ToolCall, ToolResult, validate_filters, validate_text

SEARCH_NAME = "search_fixture_papers"
SEARCH_SPEC = {
    "type": "function",
    "function": {
        "name": SEARCH_NAME,
        "description": "Search fictional offline records. Results are not academic evidence.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 250},
                "year_from": {"type": ["integer", "null"], "minimum": 1000, "maximum": 2100},
                "year_to": {"type": ["integer", "null"], "minimum": 1000, "maximum": 2100},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["query", "limit"],
            "additionalProperties": False,
        },
    },
}


ACADEMIC_SEARCH_SPEC = {
    "type": "function",
    "function": {
        "name": "search_papers",
        "description": "Search OpenAlex works for public scholarly metadata and available abstracts.",
        "parameters": SEARCH_SPEC["function"]["parameters"],
    },
}
GET_PAPER_SPEC = {
    "type": "function",
    "function": {
        "name": "get_paper",
        "description": "Look up public OpenAlex metadata and any abstract by work ID.",
        "parameters": {
            "type": "object",
            "properties": {
                "paper_id": {
                    "type": "string",
                    "description": "An OpenAlex work ID such as W123, openalex:W123, or https://openalex.org/W123.",
                },
            },
            "required": ["paper_id"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True, slots=True)
class SearchArguments:
    query: str
    limit: int
    year_from: int | None = None
    year_to: int | None = None

    def __post_init__(self) -> None:
        validate_text(self.query, "Query", 250)
        validate_filters(self.year_from, self.year_to, self.limit)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate argument")
    return fields


def _parse_object(raw: str) -> dict:
    if len(raw) > 2048:
        raise ValueError("Arguments exceed size limit")
    fields = json.loads(raw, object_pairs_hook=_unique_fields)
    if not isinstance(fields, dict):
        raise ValueError("Arguments must be an object")
    return fields


def parse_search_arguments(raw: str, request: ResearchRequest) -> SearchArguments:
    args = SearchArguments(**_parse_object(raw))
    return SearchArguments(
        query=args.query,
        limit=min(args.limit, request.max_papers),
        year_from=max(x for x in (args.year_from, request.year_from, 1000) if x is not None),
        year_to=min(x for x in (args.year_to, request.year_to, 2100) if x is not None),
    )


_FIXTURES = (
    Paper("fixture-1", "Synthetic benchmark for sparse retrieval", ("Fixture Author A",), 2022),
    Paper("fixture-2", "Synthetic benchmark for dense retrieval", ("Fixture Author B",), 2024),
)


async def search_fixture_papers(args: SearchArguments) -> tuple[Paper, ...]:
    terms = set(args.query.casefold().split())
    matches = (
        paper for paper in _FIXTURES
        if terms.intersection(paper.title.casefold().split())
        and (args.year_from is None or paper.year >= args.year_from)
        and (args.year_to is None or paper.year <= args.year_to)
    )
    return tuple(matches)[:args.limit]


SearchTool = Callable[[SearchArguments], Awaitable[tuple[Paper, ...]]]


class ToolRegistry:
    def __init__(
        self, fixture_search: SearchTool | None = search_fixture_papers,
        academic: AcademicProvider | None = None,
    ) -> None:
        self._tools = {}
        if fixture_search is not None:
            self._register(SEARCH_SPEC, parse_search_arguments, fixture_search, None)
        if academic is not None:
            async def search(args: SearchArguments) -> tuple[Paper, ...]:
                return await academic.search_papers(args.query, args.year_from, args.year_to, args.limit)

            async def get(paper_id: str) -> tuple[Paper, ...]:
                return (await academic.get_paper(paper_id),)

            self._register(ACADEMIC_SEARCH_SPEC, parse_search_arguments, search, "openalex")
            self._register(GET_PAPER_SPEC, _parse_get_arguments, get, "openalex")

    @classmethod
    def for_academic(cls, provider: AcademicProvider) -> "ToolRegistry":
        return cls(fixture_search=None, academic=provider)

    def _register(self, spec: dict, parse: Callable, execute: Callable, source: str | None) -> None:
        self._tools[spec["function"]["name"]] = (deepcopy(spec), parse, execute, source)

    @property
    def specifications(self) -> list[dict]:
        return [deepcopy(spec) for spec, *_ in self._tools.values()]

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    async def execute(self, call: ToolCall, request: ResearchRequest) -> ToolResult:
        tool = self._tools.get(call.name)
        if tool is None:
            return ToolResult(call.call_id, error="unknown_tool")
        _, parse, execute, source = tool
        try:
            args = parse(call.arguments, request)
        except (ValueError, TypeError, RecursionError):
            return ToolResult(call.call_id, error="invalid_arguments", source=source)
        try:
            return ToolResult(call.call_id, await execute(args), source=source)
        except Exception:
            return ToolResult(call.call_id, error="tool_failure", source=source)


def _parse_get_arguments(raw: str, request: ResearchRequest) -> str:
    fields = _parse_object(raw)
    if fields.keys() != {"paper_id"}:
        raise ValueError("Expected exactly one paper_id argument")
    return openalex_id(fields["paper_id"])
