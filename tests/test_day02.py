import asyncio
import json
import logging
from datetime import datetime

import httpx
import pytest

from researchpilot.academic import normalize_doi, reconstruct_abstract
from researchpilot.agent import run_agent
from researchpilot.cache import PaperCache
from researchpilot.config import load_settings
from researchpilot.openalex import OpenAlexError, OpenAlexProvider
from researchpilot.providers import OPENAI_ENDPOINT, OpenAIProvider, _encode_message
from researchpilot.schemas import ModelReply, Paper, ResearchRequest, ToolCall
from researchpilot.tools import SEARCH_NAME, ToolRegistry


def work(number, **fields):
    return {"id": f"https://openalex.org/W{number}", "title": f"Mock paper {number}", **fields}


def invoke(handler, operation, **options):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await operation(OpenAlexProvider(client, **options))

    return asyncio.run(run())


def test_search_normalizes_and_deduplicates_across_pages():
    requests = []

    def handler(request):
        requests.append(request)
        assert request.method == "GET"
        assert request.url.host == "api.openalex.org"
        assert request.url.path == "/works"
        params = request.url.params
        assert params["search"] == '"dense retrieval" AND sparse'
        assert params["filter"] == "from_publication_date:2020-01-01,to_publication_date:2025-12-31"
        assert params["per_page"] == "3"
        assert "api_key" not in params
        first = work(
            1, doi="https://doi.org/10.1234/ABC", publication_year=2024, cited_by_count=0,
            authorships=[{"author": {"display_name": " Ada "}}, False],
            open_access={"is_oa": True, "oa_status": "gold"}, is_retracted=False,
            abstract_inverted_index={"one": [1], "Word": [0, 2]},
            primary_location={"landing_page_url": "https://example.org/article"},
        )
        rows = (
            [first, work(2, doi="doi:10.1234/abc"), work(1)]
            if params["page"] == "1" else [work(3), work(4)]
        )
        return httpx.Response(200, json={"meta": {"count": 5}, "results": rows})

    papers = invoke(handler, lambda provider: provider.search_papers(
        ' "dense retrieval" AND sparse ', 2020, 2025, 3,
    ))
    assert [p.paper_id for p in papers] == ["openalex:W1", "openalex:W3", "openalex:W4"]
    assert [r.url.params["page"] for r in requests] == ["1", "2"]
    first = papers[0]
    assert first.openalex_id == "https://openalex.org/W1"
    assert first.doi == "10.1234/abc"
    assert first.authors == ("Ada",)
    assert first.year == 2024 and first.citation_count == 0
    assert first.is_open_access is True and first.open_access_status == "gold"
    assert first.is_retracted is False
    assert first.source_url == "https://example.org/article"
    assert first.abstract == "Word one Word"
    assert first.access_level == "abstract"
    assert first.provider == first.source == "openalex"
    assert datetime.fromisoformat(first.fetched_at).utcoffset().total_seconds() == 0
    assert papers[1].access_level == "metadata"


def test_empty_response_and_fixture_provenance():
    papers = invoke(lambda _: httpx.Response(200, json={"results": []}),
                    lambda provider: provider.search_papers("empty example"))
    assert papers == ()
    fixture = Paper("fixture", "Fixture", (), 2022)
    assert (fixture.provider, fixture.source, fixture.access_level) == (
        "fixture", "synthetic_fixture", "synthetic",
    )


def test_missing_and_malformed_metadata():
    raw = {
        "id": "https://openalex.org/W1", "title": [], "publication_year": True,
        "authorships": {"author": "unexpected"}, "doi": "unknown",
        "cited_by_count": -1, "is_retracted": "false", "open_access": {"is_oa": 1},
        "abstract_inverted_index": {"misplaced": [5000000]},
        "primary_location": {"landing_page_url": "javascript:invalid"},
    }
    papers = invoke(
        lambda _: httpx.Response(200, json={"results": [None, {"title": "No ID"}, raw]}),
        lambda provider: provider.search_papers("malformed example"),
    )
    paper, = papers
    assert paper.authors == ()
    assert paper.title is paper.year is paper.doi is paper.citation_count is None
    assert paper.is_retracted is paper.is_open_access is paper.abstract is None
    assert paper.source_url == "https://openalex.org/W1"
    assert paper.access_level == "metadata"


@pytest.mark.parametrize("index", [
    None, {}, {"word": [-1]}, {"word": [True]}, {"a": [0], "b": [0]}, {"missing": [1]},
])
def test_malformed_abstract_is_unknown(index):
    assert reconstruct_abstract(index) is None


@pytest.mark.parametrize(("raw", "expected"), [
    (" https://dx.doi.org/10.5555/Foo%2FBar ", "10.5555/foo/bar"),
    ("DOI: 10.23456/A.B", "10.23456/a.b"),
    ("https://example.org/10.5555/foo", None),
    ("10.5555/with space", None),
    (123, None),
])
def test_doi_normalization(raw, expected):
    assert normalize_doi(raw) == expected


@pytest.mark.parametrize("identifier", [
    "https://example.org/W1", "W1?api_key=secret", "../W1", "A1", "W0", None,
])
def test_invalid_get_ids_never_send_request(identifier):
    with pytest.raises(ValueError, match="work ID"):
        invoke(lambda _: pytest.fail("unexpected request"), lambda provider: provider.get_paper(identifier))


@pytest.mark.parametrize("args", [
    (" ", None, None, 1), ("x" * 251, None, None, 1), ("q", None, None, 0),
    ("q", None, None, 21), ("q", None, None, True), ("q", 2025, 2020, 1),
    ("q", 999, None, 1), ("q", None, 2101, 1),
])
def test_invalid_search_arguments_never_send_request(args):
    with pytest.raises(ValueError):
        invoke(lambda _: pytest.fail("unexpected request"), lambda provider: provider.search_papers(*args))


def test_bounded_paging_with_repeated_id():
    pages = []

    def handler(request):
        pages.append(request.url.params["page"])
        return httpx.Response(200, json={"results": [work(1), work(1)]})

    assert len(invoke(handler, lambda provider: provider.search_papers("duplicates", limit=2))) == 1
    assert pages == ["1", "2", "3"]


def test_cache_hit_miss_and_exact_expiry(tmp_path):
    now = [100.0]
    events, requests = [], []
    cache = PaperCache(tmp_path / "cache.sqlite3", 10, clock=lambda: now[0])

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"results": [work(1, authorships=[
            {"author": {"display_name": "Mock author"}},
        ])]})

    async def exercise(provider):
        fresh = await provider.search_papers(" cache query ")
        now[0] += 9
        assert await provider.search_papers("cache query") == fresh
        now[0] += 1
        assert (await provider.search_papers("cache query"))[0].paper_id == fresh[0].paper_id
        await provider.search_papers("cache query", year_from=2020)

    invoke(handler, exercise, cache=cache, cache_event=events.append)
    assert events == ["miss", "hit", "miss", "miss"]
    assert len(requests) == 3


def test_empty_result_cached_and_failed_response_not_cached(tmp_path):
    responses = iter([httpx.Response(200, json={"wrong_shape": []}),
                      httpx.Response(200, json={"results": []})])

    async def exercise(provider):
        with pytest.raises(OpenAlexError, match="invalid_response"):
            await provider.search_papers("empty")
        assert await provider.search_papers("empty") == ()
        assert await provider.search_papers("empty") == ()

    invoke(lambda _: next(responses), exercise, cache=PaperCache(tmp_path / "cache.sqlite3", 10))


def test_get_cache_canonicalizes_id(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json=work(42))

    async def exercise(provider):
        paper = await provider.get_paper(" https://openalex.org/w42 ")
        assert paper.paper_id == "openalex:W42"
        assert await provider.get_paper("openalex:W42") == paper
        assert await provider.get_paper("W42") == paper

    invoke(handler, exercise, cache=PaperCache(tmp_path / "cache.sqlite3", 60))
    assert calls == ["/works/W42"]


@pytest.mark.parametrize(("status", "payload", "expected", "attempts"), [
    (403, {"message": "unsafe response body"}, "http_403", 1),
    (404, {}, "http_404", 1),
    (429, {"reason": "daily_budget"}, "daily_quota_exhausted", 1),
    (429, {"reason": "requests_per_second"}, "rate_limited", 3),
    (503, {}, "http_503", 3),
])
def test_http_errors_and_retry_limits(monkeypatch, status, payload, expected, attempts):
    calls, waits = [], []

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json=payload)

    with pytest.raises(OpenAlexError, match=f"^{expected}$"):
        invoke(handler, lambda provider: provider.get_paper("W1"))
    assert len(calls) == attempts
    assert waits == ([0.25, 0.5] if attempts == 3 else [])


def test_transient_rate_limit_honors_retry_after(monkeypatch):
    waits = []

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    replies = iter([httpx.Response(429, headers={"Retry-After": "2"}, text="slow down"),
                    httpx.Response(200, json=work(1))])
    assert invoke(lambda _: next(replies), lambda provider: provider.get_paper("W1")).title == "Mock paper 1"
    assert waits == [2]


def test_retry_after_beyond_operation_deadline():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503, headers={"Retry-After": "100"})

    with pytest.raises(OpenAlexError, match="http_503"):
        invoke(handler, lambda provider: provider.get_paper("W1"), deadline_seconds=0.1)
    assert len(calls) == 1


def test_network_timeout_retry_and_redaction():
    requests = []

    def handler(request):
        requests.append(request)
        raise httpx.ReadTimeout("sensitive transport detail", request=request)

    with pytest.raises(OpenAlexError, match="^network_timeout$"):
        invoke(handler, lambda provider: provider.get_paper("W1"), retries=0)
    assert len(requests) == 1
    assert requests[0].extensions["timeout"]["read"] <= 10


def quota(**overrides):
    return {"rate_limit": {
        "daily_budget_usd": 1, "daily_remaining_usd": 0.5, "prepaid_balance_usd": 0,
        "endpoint_costs_usd": {"search": 0.001}, **overrides,
    }}


@pytest.mark.parametrize(("overrides", "error"), [
    ({"prepaid_balance_usd": 1}, "free_quota_unverified"),
    ({"daily_budget_usd": 20}, "free_quota_unverified"),
    ({"daily_remaining_usd": 0}, "daily_quota_exhausted"),
])
def test_only_free_quota(overrides, error):
    def handler(request):
        assert request.url.path == "/rate-limit"
        return httpx.Response(200, json=quota(**overrides))

    with pytest.raises(OpenAlexError, match=f"^{error}$"):
        invoke(handler, lambda provider: provider.search_papers("free"), api_key="mock-credential")


def test_credentials_omitted_from_logs_errors_and_cache(tmp_path, caplog):
    key = "mock-secret-key-123"
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "cache.sqlite3"

    def handler(request):
        assert request.url.params["api_key"] == key
        if request.url.path == "/rate-limit":
            return httpx.Response(200, json=quota() | {"api_key": key})
        if request.url.path == "/works/W1":
            return httpx.Response(403, json={"message": str(request.url)})
        if request.url.path == "/works/W2":
            return httpx.Response(200, json=work(2, doi=key))
        return httpx.Response(200, json={"results": [work(1)]})

    async def exercise(provider):
        await provider.search_papers("safe academic query")
        with pytest.raises(OpenAlexError, match="^http_403$"):
            await provider.get_paper("W1")
        with pytest.raises(OpenAlexError, match="^invalid_response$"):
            await provider.get_paper("W2")

    invoke(handler, exercise, api_key=key, cache=PaperCache(path, 60))
    assert key not in caplog.text
    assert b"api_key=" not in path.read_bytes()
    assert key.encode() not in path.read_bytes()


def test_registry_routes_academic_calls_and_inherits_request_limits():
    class Model:
        async def complete(self, messages):
            if len(messages) == 1:
                return ModelReply(calls=(
                    ToolCall("s", "search_papers", '{"query":"agent query","limit":3}'),
                    ToolCall("g", "get_paper", '{"paper_id":"openalex:W42"}'),
                    ToolCall("bad", "get_paper", '{"paper_id":"W42","url":"https://example.org"}'),
                ))
            search, get, invalid = messages[-3:]
            assert search.papers == ()
            assert json.loads(_encode_message(search)["content"])["source"] == "openalex"
            assert get.papers[0].paper_id == "openalex:W42"
            assert invalid.error == "invalid_arguments"
            return ModelReply(answer="Done")

    def handler(request):
        if request.url.path == "/works":
            assert request.url.params["per_page"] == "1"
            assert "from_publication_date:2020" in request.url.params["filter"]
            return httpx.Response(200, json={"results": []})
        assert request.url.path == "/works/W42"
        return httpx.Response(200, json=work(42))

    result = invoke(handler, lambda provider: run_agent(
        ResearchRequest("request", year_from=2020, max_papers=1), Model(), load_settings({}),
        academic=provider,
    ))
    assert result.status == "complete"
    assert result.model_calls == 2 and result.tool_calls == 3
    assert "tool 1: ok (0 papers)" in result.trace


def test_outer_deadline_cancels_inflight_academic_request():
    async def handler(_):
        await asyncio.sleep(10)
        pytest.fail("request was not cancelled")

    async def exercise(provider):
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.01):
                await provider.search_papers("deadline")

    invoke(handler, exercise)


def test_academic_registry_is_opt_in():
    class Model:
        async def complete(self, messages):
            if len(messages) == 1:
                return ModelReply(calls=(ToolCall("g", "get_paper", '{"paper_id":"W42"}'),))
            assert messages[-1].error == "unknown_tool"
            return ModelReply(answer="Done")

    result = asyncio.run(run_agent(ResearchRequest("request"), Model(), load_settings({})))
    assert result.status == "complete"
    assert result.tool_calls == 1
    assert "tool 1: unrecognized_tool requested" in result.trace


def test_outer_deadline_cancels_retry_backoff():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "10"})

    async def exercise(provider):
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.01):
                await provider.search_papers("deadline")

    invoke(handler, exercise)
    assert len(calls) == 1


def test_openai_academic_payload_dispatch_and_correlated_observations():
    instructions = "Report retrieved OpenAlex IDs and label abstracts."
    model_calls, academic_calls = [], []
    proposals = [
        ("search-1", "search_papers", {"query": "dense retrieval", "limit": 3}),
        ("lookup-2", "get_paper", {"paper_id": "openalex:W42"}),
    ]

    def model_response(request):
        assert request.method == "POST" and str(request.url) == OPENAI_ENDPOINT
        body = json.loads(request.content)
        turn = len(model_calls)
        model_calls.append(body)
        tools = {tool["function"]["name"]: tool["function"] for tool in body["tools"]}
        assert set(tools) == {"search_papers", "get_paper"}
        assert tools["search_papers"]["parameters"]["required"] == ["query", "limit"]
        assert tools["get_paper"]["parameters"]["required"] == ["paper_id"]
        assert all(not tool["parameters"]["additionalProperties"] for tool in tools.values())
        assert body["tool_choice"] == ("required" if turn == 0 else "auto")
        assert body["messages"][0] == {"role": "system", "content": instructions}
        assert SEARCH_NAME not in request.content.decode()
        if turn:
            assistant, observation = body["messages"][-2:]
            call_id, name, args = proposals[turn - 1]
            assert assistant["role"] == "assistant" and observation["role"] == "tool"
            call, = assistant["tool_calls"]
            assert call["id"] == observation["tool_call_id"] == call_id
            assert call["function"]["name"] == name
            assert json.loads(call["function"]["arguments"]) == args
            data = json.loads(observation["content"])
            assert data["source"] == "openalex" and data["error"] is None
            assert data["papers"][0]["paper_id"] == "openalex:W42"
            assert data["papers"][0]["access_level"] == ("metadata" if turn == 1 else "abstract")
        message = {"role": "assistant"}
        if turn < len(proposals):
            call_id, name, args = proposals[turn]
            message["tool_calls"] = [{
                "id": call_id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }]
            finish_reason = "tool_calls"
        else:
            message["content"] = "OpenAlex W42 has an abstract."
            finish_reason = "stop"
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": finish_reason}]})

    def academic_response(request):
        path = request.url.path
        academic_calls.append(path)
        if path == "/works":
            assert request.url.params["search"] == "dense retrieval"
            assert request.url.params["per_page"] == "1"
            return httpx.Response(200, json={"results": [work(42)]})
        assert path == "/works/W42"
        return httpx.Response(200, json=work(42, abstract_inverted_index={"Example": [0]}))

    async def exercise(academic):
        async with httpx.AsyncClient(transport=httpx.MockTransport(model_response)) as model_client:
            model = OpenAIProvider(
                model_client, "test-model", "test-key", tool_registry=ToolRegistry.for_academic(academic),
                system_instructions=instructions, first_tool_choice="required",
            )
            return await run_agent(ResearchRequest("Find an abstract", max_papers=1), model, load_settings({}))

    result = invoke(academic_response, exercise)
    assert result.status == "complete"
    assert result.answer == "OpenAlex W42 has an abstract."
    assert (result.model_calls, result.tool_calls) == (3, 2)
    assert academic_calls == ["/works", "/works/W42"]


def test_openai_academic_registry_blocks_fixture_and_invalid_calls_at_runtime():
    calls = [
        {"id": "fixture", "type": "function", "function": {
            "name": SEARCH_NAME, "arguments": '{"query":"retrieval","limit":1}',
        }},
        {"id": "invalid", "type": "function", "function": {
            "name": "get_paper", "arguments": '{"paper_id":"https://example.org/W42"}',
        }},
    ]

    def model_response(request):
        body = json.loads(request.content)
        assert body["tool_choice"] == "auto"
        assert "fixtures" not in body["messages"][0]["content"]
        if len(body["messages"]) == 2:
            return httpx.Response(200, json={"choices": [{
                "finish_reason": "tool_calls", "message": {"role": "assistant", "tool_calls": calls},
            }]})
        observations = body["messages"][-2:]
        assert [(item["tool_call_id"], json.loads(item["content"])["error"]) for item in observations] == [
            ("fixture", "unknown_tool"), ("invalid", "invalid_arguments"),
        ]
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"role": "assistant", "content": "No results."},
        }]})

    async def exercise(academic):
        async with httpx.AsyncClient(transport=httpx.MockTransport(model_response)) as model_client:
            registry = ToolRegistry.for_academic(academic)
            with pytest.raises(ValueError, match="must be registered"):
                OpenAIProvider(
                    model_client, "test-model", "test-key", tool_registry=registry, first_tool_choice=SEARCH_NAME,
                )
            model = OpenAIProvider(model_client, "test-model", "test-key", tool_registry=registry)
            return await run_agent(ResearchRequest("Academic request"), model, load_settings({}))

    assert invoke(lambda _: pytest.fail("unexpected academic request"), exercise).status == "complete"


def test_singleton_accepts_matching_canonical_identity():
    def handler(request):
        assert request.url.path == "/works/W42"
        return httpx.Response(200, json={"id": "https://openalex.org/w42", "title": "Matching work"})

    paper = invoke(handler, lambda provider: provider.get_paper(" openalex:W42 "))
    assert paper.paper_id == "openalex:W42"


def test_singleton_rejects_mismatched_identity_and_only_caches_matching_response(tmp_path):
    replies = iter([work(43), work(42)])
    cache = PaperCache(tmp_path / "cache.sqlite3", 60)
    events = []

    def handler(request):
        assert request.url.path == "/works/W42"
        return httpx.Response(200, json=next(replies))

    async def exercise(provider):
        with pytest.raises(OpenAlexError, match="^identity_mismatch$"):
            await provider.get_paper("W42")
        assert cache.get("openalex", ("get", "W42")) is None
        paper = await provider.get_paper("W42")
        assert paper.paper_id == "openalex:W42"
        assert await provider.get_paper("W42") == paper

    invoke(handler, exercise, cache=cache, cache_event=events.append)
    assert events == ["miss", "miss", "hit"]


def test_singleton_does_not_follow_redirect():
    def handler(request):
        assert request.url.path == "/works/W42"
        return httpx.Response(301, headers={"Location": "https://api.openalex.org/works/W43"})

    with pytest.raises(OpenAlexError, match="^http_301$"):
        invoke(handler, lambda provider: provider.get_paper("W42"))


def test_search_accepts_maximum_length_unicode_with_escaped_keys_and_query():
    from researchpilot.tools import parse_search_arguments

    arguments = {"query": "🧪" * 250, "year_from": 1000, "year_to": 2100, "limit": 20}
    raw = json.dumps(arguments, ensure_ascii=True)
    for key in arguments:
        escaped_key = "".join(f"\\u{ord(char):04x}" for char in key)
        raw = raw.replace(f'"{key}"', f'"{escaped_key}"')
    assert len(raw) > 2048
    parsed = parse_search_arguments(raw, ResearchRequest("test", year_from=2024, max_papers=2))
    assert (parsed.query, parsed.year_from, parsed.year_to, parsed.limit) == (arguments["query"], 2024, 2100, 2)


@pytest.mark.parametrize("raw", [
    " " * 3301 + '{"query":"retrieval","limit":1}',
    json.dumps({"query": "🧪" * 251, "limit": 1}),
    r'{"query":"\uD800","limit":1}',
    r'{"query":"retrieval","\u0071uery":"duplicate","limit":1}',
    '{"query":"retrieval","limit":1,"extra":true}',
    '{"query":"retrieval","limit":21}',
    '{"query":"retrieval","limit":1,"year_from":999}',
    '{"query":"retrieval","limit":1,}',
])
def test_search_rejects_oversized_or_malformed_arguments(raw):
    result = asyncio.run(ToolRegistry().execute(ToolCall("search", SEARCH_NAME, raw), ResearchRequest("test")))
    assert result.error == "invalid_arguments"
