"""Allowlisted academic tools and the synthetic fixture search."""

import json
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Literal

from .academic import AcademicProvider, openalex_id
from .documents import ingest_abstract, validate_paper_id
from .local_work import local_work
from .retrieval import (
    MAX_K, MAX_PAPER_IDS, MAX_QUERY_LENGTH, EvidenceBackend, RetrievalResult, evidence_in_scope, validate_retrieval,
)
from .schemas import (
    FatalAcademicError, Paper, ResearchRequest, RetrievalEligibility, SourceIneligible, SourceIssue, ToolCall, ToolResult, validate_filters, validate_text,
)

# Allow 250 surrogate-pair escapes, escaped keys, filters and JSON syntax.
MAX_SEARCH_ARGUMENTS = 3300

# Allow 500 surrogate-pair escapes and 20 fully escaped canonical IDs, plus JSON syntax.
MAX_EVIDENCE_ARGUMENTS = 22000
RETRIEVE_NAME = "retrieve_evidence"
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


def _retrieval_spec(synthetic: bool) -> dict:
    corpus = "fictional fixtures" if synthetic else "OpenAlex abstracts"
    canonical = "fixture-<id>" if synthetic else "openalex:W<positive integer>"
    pattern = r"^fixture-[A-Za-z0-9_-]{1,100}$" if synthetic else r"^openalex:W[1-9][0-9]{0,19}$"
    return {
        "type": "function",
        "function": {
            "name": RETRIEVE_NAME,
            "description": f"Retrieve source spans from indexed {corpus}. Use only IDs in the latest eligible_paper_ids.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": MAX_QUERY_LENGTH},
                    "paper_ids": {
                        "type": "array", "minItems": 1, "maxItems": MAX_PAPER_IDS,
                        "description": f"Unique canonical {canonical} IDs from the current eligible set.",
                        "uniqueItems": True, "items": {"type": "string", "maxLength": 120, "pattern": pattern},
                    },
                    "k": {"type": "integer", "minimum": 1, "maximum": MAX_K},
                },
                "required": ["query", "paper_ids", "k"],
                "additionalProperties": False,
            },
        },
    }


@dataclass(frozen=True, slots=True)
class EvidenceArguments:
    query: str
    paper_ids: list[str]
    k: int

    def __post_init__(self) -> None:
        validate_retrieval(self.query, self.paper_ids, self.k)


@dataclass(frozen=True, slots=True)
class SearchArguments:
    query: str
    limit: int
    year_from: int | None = None
    year_to: int | None = None

    def __post_init__(self) -> None:
        validate_text(self.query, "Query", 250)
        self.query.encode("utf-8")
        validate_filters(self.year_from, self.year_to, self.limit)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate argument")
    return fields


def _parse_object(raw: str, *, limit: int = 2048) -> dict:
    if len(raw) > limit:
        raise ValueError("Arguments exceed size limit")
    fields = json.loads(raw, object_pairs_hook=_unique_fields)
    if not isinstance(fields, dict):
        raise ValueError("Arguments must be an object")
    return fields


@dataclass(frozen=True, slots=True)
class ArgumentDiagnostic:
    code: str
    field: str | None = None
    expected: str | None = None
    requested_id_count: int | None = None
    canonical_ids_valid: bool | None = None
    selected_membership_valid: bool | None = None


class EvidenceArgumentError(ValueError):
    def __init__(self, diagnostic: ArgumentDiagnostic) -> None:
        self.diagnostic = diagnostic
        super().__init__(diagnostic.code)


def parse_evidence_arguments(
    raw: str, request: ResearchRequest, corpus: Literal["academic", "synthetic"],
) -> EvidenceArguments:
    if len(raw) > MAX_EVIDENCE_ARGUMENTS:
        raise EvidenceArgumentError(ArgumentDiagnostic("arguments_too_long", expected="bounded JSON object"))
    try:
        fields = json.loads(raw, object_pairs_hook=_unique_fields)
    except (json.JSONDecodeError, RecursionError):
        raise EvidenceArgumentError(ArgumentDiagnostic("malformed_json", expected="JSON object")) from None
    except ValueError:
        raise EvidenceArgumentError(ArgumentDiagnostic("invalid_json_object", expected="unique object fields")) from None
    if not isinstance(fields, dict):
        raise EvidenceArgumentError(ArgumentDiagnostic("invalid_argument_type", expected="JSON object"))
    ids = fields.get("paper_ids")
    count = len(ids) if isinstance(ids, list) else None

    def reject(code, field=None, expected=None, canonical=None):
        raise EvidenceArgumentError(ArgumentDiagnostic(code, field, expected, count, canonical))

    required = ("query", "paper_ids", "k")
    for field in required:
        if field not in fields:
            reject("missing_field", field)
    if fields.keys() != set(required):
        reject("extra_field", expected="query, paper_ids, k")
    query, k = fields["query"], fields["k"]
    try:
        validate_text(query, "Retrieval query", MAX_QUERY_LENGTH)
        query.encode("utf-8")
    except (ValueError, TypeError):
        reject("invalid_query", "query", f"nonblank UTF-8 string up to {MAX_QUERY_LENGTH} characters")
    if type(k) is not int or not 1 <= k <= MAX_K:
        reject("invalid_k", "k", f"integer from 1 to {MAX_K}")
    if not isinstance(ids, list) or not ids:
        reject("invalid_id_list", "paper_ids", "nonempty array of canonical strings")
    if len(ids) > min(request.max_papers, MAX_PAPER_IDS):
        reject("paper_budget_exceeded", "paper_ids", f"at most {min(request.max_papers, MAX_PAPER_IDS)} IDs")
    if any(type(paper_id) is not str for paper_id in ids):
        reject("invalid_id_type", "paper_ids", "array of strings")
    try:
        for paper_id in ids:
            validate_text(paper_id, "Paper ID", 120)
            validate_paper_id(paper_id, corpus)
    except (ValueError, TypeError):
        reject("noncanonical_id", "paper_ids", "canonical IDs in the current corpus", False)
    if len(set(ids)) != len(ids):
        reject("duplicate_ids", "paper_ids", "unique canonical IDs", True)
    return EvidenceArguments(query, ids, k)


def parse_search_arguments(raw: str, request: ResearchRequest) -> SearchArguments:
    args = SearchArguments(**_parse_object(raw, limit=MAX_SEARCH_ARGUMENTS))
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
        evidence: EvidenceBackend | None = None,
        *,
        paper_mode: Literal["academic", "synthetic"] | None = None,
    ) -> None:
        self._tools = {}
        if fixture_search is not None:
            self._register(SEARCH_SPEC, parse_search_arguments, fixture_search, None)
        if paper_mode is not None and (
            paper_mode not in ("academic", "synthetic") or academic is None or fixture_search is not None
        ):
            raise ValueError("MCP paper tools require an explicit provider and corpus")
        if academic is not None:
            async def search(args: SearchArguments) -> tuple[Paper, ...]:
                return await academic.search_papers(args.query, args.year_from, args.year_to, args.limit)

            async def get(paper_id: str) -> tuple[Paper, ...]:
                return (await academic.get_paper(paper_id),)

            if paper_mode is None:
                self._register(ACADEMIC_SEARCH_SPEC, parse_search_arguments, search, "openalex")
                self._register(GET_PAPER_SPEC, _parse_get_arguments, get, "openalex")
            else:
                source = "synthetic_fixture" if paper_mode == "synthetic" else "openalex"
                search_spec = deepcopy(ACADEMIC_SEARCH_SPEC)
                get_spec = deepcopy(GET_PAPER_SPEC)
                corpus = "fictional fixtures" if paper_mode == "synthetic" else "OpenAlex works"
                search_spec["function"]["description"] = f"Search {corpus} for paper records."
                get_spec["function"]["description"] = f"Get a record from {corpus} by canonical paper ID."
                get_spec["function"]["parameters"]["properties"]["paper_id"] = {
                    "type": "string", "maxLength": 120,
                    "pattern": r"^fixture-[A-Za-z0-9_-]{1,100}$" if paper_mode == "synthetic"
                    else r"^openalex:W[1-9][0-9]{0,19}$",
                }

                def parse_get(raw: str, request: ResearchRequest) -> tuple[str, ResearchRequest]:
                    return parse_canonical_lookup(raw, paper_mode), request

                async def scoped_get(parsed: tuple[str, ResearchRequest]) -> tuple[Paper, ...]:
                    paper_id, request = parsed
                    paper = await academic.get_paper(paper_id)
                    if paper.paper_id != paper_id:
                        raise ValueError("Paper identity mismatch")
                    if not evidence_in_scope(paper.year, paper.is_retracted, request.year_from, request.year_to):
                        # Validate the corpus and entity identity without inspecting or returning the abstract.
                        ingest_abstract(replace(paper, abstract=None), paper_mode)
                        if paper.is_retracted is True:
                            raise SourceIneligible(SourceIssue(paper_id, "retracted"))
                        if paper.is_retracted is False or paper.is_retracted is None:
                            raise SourceIneligible(SourceIssue(paper_id, "out_of_scope"))
                        raise ValueError("Invalid retraction status")
                    return (paper,)

                self._register(search_spec, parse_search_arguments, search, source)
                self._register(get_spec, parse_get, scoped_get, source)

        if evidence is not None:
            corpus = evidence.corpus
            synthetic = corpus == "synthetic"
            expected_labels = ("fixture", "synthetic") if synthetic else ("openalex", "abstract")
            if (
                corpus not in ("academic", "synthetic")
                or (paper_mode is not None and corpus != paper_mode)
                or (synthetic and academic is not None and paper_mode is None)
                or (not synthetic and fixture_search is not None)
                or not callable(evidence.retrieve_evidence)
            ):
                raise ValueError("Evidence backend does not match registry mode")

            async def retrieve(parsed: tuple[EvidenceArguments, ResearchRequest]) -> RetrievalResult:
                args, request = parsed
                bounds = {}
                if request.year_from is not None or request.year_to is not None:
                    bounds = {"year_from": request.year_from, "year_to": request.year_to}
                result = await local_work(
                    evidence.retrieve_evidence, args.query, args.paper_ids, args.k, **bounds,
                )
                if (
                    result.corpus != corpus or len(result.evidence) > args.k
                    or any(
                        item.corpus != corpus or item.paper_id not in args.paper_ids
                        or (item.provider, item.access_level) != expected_labels
                        or not evidence_in_scope(item.year, item.is_retracted, request.year_from, request.year_to)
                        for item in result.evidence
                    )
                ):
                    raise ValueError("Evidence result escaped the selected scope")
                return result

            def parse_evidence(raw: str, request: ResearchRequest) -> tuple[EvidenceArguments, ResearchRequest]:
                return parse_evidence_arguments(raw, request, corpus), request

            source = "synthetic_fixture" if synthetic else "openalex"
            self._register(_retrieval_spec(synthetic), parse_evidence, retrieve, source)

    @classmethod
    def for_academic(
        cls, provider: AcademicProvider, evidence: EvidenceBackend | None = None,
    ) -> "ToolRegistry":
        return cls(fixture_search=None, academic=provider, evidence=evidence)

    def _register(self, spec: dict, parse: Callable, execute: Callable, source: str | None) -> None:
        self._tools[spec["function"]["name"]] = (deepcopy(spec), parse, execute, source)

    @property
    def specifications(self) -> list[dict]:
        return [deepcopy(spec) for spec, *_ in self._tools.values()]

    @staticmethod
    def with_retrieval_constraints(tools: list[dict], eligibility: RetrievalEligibility) -> list[dict]:
        """Constrain a private copy of the advertised specifications."""
        for tool in tools:
            function = tool["function"]
            if function["name"] == RETRIEVE_NAME:
                if not eligibility.eligible_paper_ids:
                    return [entry for entry in tools if entry is not tool]
                ids = function["parameters"]["properties"]["paper_ids"]
                ids["items"]["enum"] = list(eligibility.eligible_paper_ids)
                ids["maxItems"] = min(ids["maxItems"], eligibility.selection_limit, len(eligibility.eligible_paper_ids))
                break
        return tools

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
            result = await execute(args)
            if isinstance(result, RetrievalResult):
                return ToolResult(call.call_id, source=source, retrieval=result)
            return ToolResult(call.call_id, result, source=source)
        except FatalAcademicError as exc:
            return ToolResult(call.call_id, error=exc.code, source=source)
        except SourceIneligible as exc:
            return ToolResult(call.call_id, error="tool_failure", source=source, source_issue=exc.issue)
        except Exception:
            return ToolResult(call.call_id, error="tool_failure", source=source)


def parse_canonical_lookup(raw: str, corpus: Literal["academic", "synthetic"]) -> str:
    fields = _parse_object(raw)
    if fields.keys() != {"paper_id"}:
        raise ValueError("Expected exactly one paper_id argument")
    paper_id = fields["paper_id"]
    validate_paper_id(paper_id, corpus)
    return paper_id


def _parse_get_arguments(raw: str, request: ResearchRequest) -> str:
    fields = _parse_object(raw)
    if fields.keys() != {"paper_id"}:
        raise ValueError("Expected exactly one paper_id argument")
    return openalex_id(fields["paper_id"])
