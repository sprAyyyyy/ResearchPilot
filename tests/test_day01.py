import asyncio
import json
from dataclasses import replace
from unittest.mock import AsyncMock

import httpx
import pytest

from researchpilot.agent import run_agent
from researchpilot.cli import main
from researchpilot.config import load_settings
from researchpilot.providers import OPENAI_ENDPOINT, OpenAIProvider
from researchpilot.schemas import ModelReply, Paper, ResearchRequest, ToolCall, ToolResult
from researchpilot.tools import SEARCH_NAME, SearchArguments

SETTINGS = load_settings({})
REQUEST = ResearchRequest("Find synthetic retrieval records", year_from=2023, max_papers=1)
CALL = ToolCall("call-1", SEARCH_NAME, '{"query":"retrieval","limit":2}')
PAPER = Paper("test-fixture", "Test fixture", ("Fixture Author",), 2024)


class FakeModel:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.history = []

    async def complete(self, messages):
        self.history.append(messages)
        return next(self.replies)


def run(provider, settings=SETTINGS, **kwargs):
    return asyncio.run(run_agent(REQUEST, provider, settings, **kwargs))


def test_tool_round_trip_and_request_filters():
    proposal = ModelReply(calls=(CALL,))
    model = FakeModel(proposal, ModelReply(answer="Fixture returned."))
    search = AsyncMock(return_value=(PAPER,))

    result = run(model, search=search)

    search.assert_awaited_once_with(SearchArguments("retrieval", 1, 2023, 2100))
    assert model.history == [
        (REQUEST,), (REQUEST, proposal, ToolResult(CALL.call_id, (PAPER,))),
    ]
    assert (result.status, result.model_calls, result.tool_calls) == ("complete", 2, 1)
    assert result.answer == "Fixture returned."


@pytest.mark.parametrize(
    ("call", "error"),
    [
        (replace(CALL, name="secret-unknown-name"), "unknown_tool"),
        (replace(CALL, arguments="{"), "invalid_arguments"),
        (replace(CALL, arguments="[]"), "invalid_arguments"),
        (replace(CALL, arguments='{"query":"q","limit":true}'), "invalid_arguments"),
        (replace(CALL, arguments='{"query":"q","limit":1,"extra":0}'), "invalid_arguments"),
        (replace(CALL, arguments='{"query":"q","limit":1,"limit":2}'), "invalid_arguments"),
        (replace(CALL, arguments='{"query":"q","limit":1,"year_to":2022}'), "invalid_arguments"),
    ],
)
def test_rejected_call_is_a_correlated_observation(call, error):
    model = FakeModel(ModelReply(calls=(call,)), ModelReply(answer="Recovered."))
    search = AsyncMock()

    result = run(model, search=search)

    search.assert_not_awaited()
    assert model.history[-1][-1] == ToolResult(call.call_id, error=error)
    assert result.tool_calls == 1
    assert "secret-unknown-name" not in repr(result.trace)


def test_tool_exception_becomes_sanitized_observation():
    search = AsyncMock(side_effect=RuntimeError("secret-tool-error"))
    model = FakeModel(ModelReply(calls=(CALL,)), ModelReply(answer="Recovered."))
    result = run(model, search=search)
    assert model.history[-1][-1] == ToolResult(CALL.call_id, error="tool_failure")
    assert "secret-tool-error" not in repr(result)


def test_model_call_limit():
    model = FakeModel(ModelReply(calls=(CALL,)))
    result = run(model, replace(SETTINGS, max_model_calls=1))
    assert (result.status, result.model_calls, result.tool_calls) == ("model_limit", 1, 1)


def test_tool_call_limit_stops_inside_batch():
    model = FakeModel(ModelReply(calls=(CALL, replace(CALL, call_id="call-2"))))
    search = AsyncMock(return_value=(PAPER,))
    result = run(model, replace(SETTINGS, max_tool_calls=1), search=search)
    search.assert_awaited_once()
    assert (result.status, result.model_calls, result.tool_calls) == ("tool_limit", 1, 1)


def test_duplicate_call_ids_stop_before_second_dispatch():
    model = FakeModel(ModelReply(calls=(CALL,)), ModelReply(calls=(CALL,)))
    search = AsyncMock(return_value=(PAPER,))
    result = run(model, search=search)
    search.assert_awaited_once()
    assert (result.status, result.model_calls, result.tool_calls) == ("provider_error", 2, 1)


@pytest.mark.parametrize("stage", ["model", "tool"])
def test_expired_deadline_cancels_waiting_operation(stage):
    cancelled = []

    async def slow(*args):
        try:
            await asyncio.Future()
        finally:
            cancelled.append(stage)

    model = FakeModel(ModelReply(calls=(CALL,)))
    search = AsyncMock()
    if stage == "model":
        model.complete = slow
    else:
        search.side_effect = slow
    result = run(model, replace(SETTINGS, run_timeout_seconds=0.01), search=search)
    assert cancelled == [stage]
    assert result.status == "deadline"
    assert (result.model_calls, result.tool_calls) == (1, int(stage == "tool"))


@pytest.mark.parametrize("fields", [{"question": " "}, {"max_papers": True}, {"year_from": 2025, "year_to": 2024}])
def test_research_request_rejects_invalid_input(fields):
    with pytest.raises(ValueError):
        replace(REQUEST, **fields)


def test_openai_wire_roles_and_call_id():
    requests = []

    def respond(request):
        assert str(request.url) == OPENAI_ENDPOINT
        payload = json.loads(request.content)
        requests.append(payload)
        if len(requests) == 1:
            choice = {
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "reasoning_content": "private-reasoning",
                    "tool_calls": [{
                        "id": CALL.call_id, "type": "function",
                        "function": {"name": CALL.name, "arguments": CALL.arguments},
                    }],
                },
            }
        else:
            choice = {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Fixture found."},
            }
        return httpx.Response(200, json={"choices": [choice]})

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return await run_agent(REQUEST, OpenAIProvider(client, "test-model", "test-key"), SETTINGS)

    result = asyncio.run(exercise())
    assert result.status == "complete"
    assert requests[0]["tool_choice"]["function"]["name"] == SEARCH_NAME
    messages = requests[1]["messages"]
    assert [message["role"] for message in messages] == ["system", "user", "assistant", "tool"]
    assert messages[-1]["tool_call_id"] == messages[-2]["tool_calls"][0]["id"] == CALL.call_id
    assert json.loads(messages[-1]["content"])["papers"][0]["paper_id"] == "fixture-2"
    assert "private-reasoning" not in repr((requests, result))


@pytest.mark.parametrize(
    "response", [httpx.Response(429, text="secret-provider-error"), httpx.Response(200, json={})],
)
def test_provider_failures_are_sanitized(response):
    async def exercise():
        transport = httpx.MockTransport(lambda _: response)
        async with httpx.AsyncClient(transport=transport) as client:
            return await run_agent(REQUEST, OpenAIProvider(client, "test-model", "test-key"), SETTINGS)

    result = asyncio.run(exercise())
    assert result.status == "provider_error"
    assert (result.model_calls, result.tool_calls) == (1, 0)
    assert "secret-provider-error" not in repr(result)


def test_cli_defaults_to_offline_even_with_live_settings(monkeypatch, capsys):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    assert main([]) == 0
    output = capsys.readouterr().out
    assert "Offline fake model" in output
    assert "tool 1: ok (2 fixtures)" in output
    assert "Calls: model=2, tool=1" in output
    assert "test-key" not in output
