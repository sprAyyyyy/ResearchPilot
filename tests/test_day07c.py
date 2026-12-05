import asyncio
import json
from functools import partial

import httpx
import pytest

from researchpilot.academic_accounting import ACADEMIC_DISPATCH, append_event, read_accounting
from researchpilot.cache import PaperCache
from researchpilot.openalex import OpenAlexError, OpenAlexProvider
from researchpilot.schemas import ResearchRequest
from researchpilot.tools import EvidenceArgumentError, parse_evidence_arguments


@pytest.mark.parametrize(("patch", "code", "field"), [
    (None, "malformed_json", None),
    ({"query": None}, "missing_field", "query"),
    ({"UNTRUSTED_FIELD": "raw credential-like text"}, "extra_field", None),
    ({"query": " "}, "invalid_query", "query"),
    ({"paper_ids": [42]}, "invalid_id_type", "paper_ids"),
    ({"paper_ids": ["W123"]}, "noncanonical_id", "paper_ids"),
    ({"paper_ids": ["openalex:W1"] * 2}, "duplicate_ids", "paper_ids"),
    ({"paper_ids": ["openalex:W1", "openalex:W2", "openalex:W3"]}, "paper_budget_exceeded", "paper_ids"),
    ({"k": True}, "invalid_k", "k"),
])
def test_retrieval_diagnostic_uses_fixed_fields_and_codes(patch, code, field):
    fields = {"query": "rank", "paper_ids": ["openalex:W123"], "k": 1}
    if patch and patch.get("query", True) is None:
        del fields["query"]
    elif patch:
        fields.update(patch)
    raw = json.dumps(fields) if patch is not None else "{raw credential-like text"
    with pytest.raises(EvidenceArgumentError) as raised:
        parse_evidence_arguments(raw, ResearchRequest("Public test", max_papers=2), "academic")
    assert (raised.value.diagnostic.code, raised.value.diagnostic.field) == (code, field)
    assert "credential-like" not in repr(raised.value.diagnostic)
    assert "UNTRUSTED_FIELD" not in repr(raised.value.diagnostic)


def test_exact_openalex_transmission_accounting(tmp_path):
    path = tmp_path / "counter"
    sent = []

    async def respond(request):
        sent.append(request.url.path)
        if request.url.path == "/rate-limit":
            return httpx.Response(200, json={"rate_limit": {
                "daily_budget_usd": 1, "prepaid_balance_usd": 0, "daily_remaining_usd": 1,
                "endpoint_costs_usd": {"search": 0.001, "singleton": 0},
            }})
        if request.url.path == "/works":
            page = int(request.url.params["page"])
            ids = [1, 1] if page == 1 else [2]
            return httpx.Response(200, json={"results": [{"id": f"https://openalex.org/W{i}"} for i in ids]})
        if request.url.path == "/works/W3":
            raise asyncio.CancelledError
        return httpx.Response(503)

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = OpenAlexProvider(client, api_key="private-test-key", retries=0,
                                       cache=PaperCache(tmp_path / "cache.db", 60),
                                       account_event=partial(append_event, path))
            await provider.preflight_free_run(12)
            token = ACADEMIC_DISPATCH.set(1)
            try:
                assert len(await provider.search_papers("rank", limit=2)) == 2
                ACADEMIC_DISPATCH.set(2)
                assert len(await provider.search_papers("rank", limit=2)) == 2
                ACADEMIC_DISPATCH.set(3)
                with pytest.raises(OpenAlexError):
                    await provider.get_paper("W4")
                ACADEMIC_DISPATCH.set(4)
                with pytest.raises(asyncio.CancelledError):
                    await provider.get_paper("W3")
            finally:
                ACADEMIC_DISPATCH.reset(token)

    asyncio.run(check())
    report = read_accounting(path)
    assert sent == ["/rate-limit", "/rate-limit", "/works", "/works", "/works/W4", "/works/W3"]
    assert [report[k] for k in ("http_attempts", "quota", "search_page", "singleton", "cache_hits", "failed", "cancelled")] == [
        6, 2, 2, 2, 1, 1, 1,
    ]
    assert [row["dispatch"] for row in report["requests"]] == [0, 1, 1, 1, 3, 4]
    assert report["cache_hit_dispatches"] == [2]
    assert "private-test-key" not in path.read_text()
