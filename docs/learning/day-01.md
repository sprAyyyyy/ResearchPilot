# Day 1 — Agent foundation and function calling

## Concepts in the implemented demo

| Concept | Where to look | What happens |
|---|---|---|
| LLM and agent | `providers.py` and `agent.py` | The model proposes a tool call or returns an answer. The agent owns conversation state, dispatch, authorization, budgets, and termination. The offline provider is a scripted substitute for the LLM. |
| Function calling and tool calling | `tools.py` and `OpenAIProvider.complete()` | Function calling is the provider's structured request to invoke a named function. Tool calling covers the host-side workflow from advertisement through dispatch and observation. The API represents this tool with `type: "function"`. |
| Schema and structured arguments | `SEARCH_SPEC`, `SearchArguments`, and `parse_search_arguments()` | The JSON schema tells the model which fields to send. The runtime parses the JSON string, rejects duplicate or extra keys, validates types and ranges, and applies the user's filters and paper cap. |
| Roles and correlation | `providers._encode_message()` | A `system` message sets the demo policy. A `user` message carries the request. An `assistant` message proposes calls or answers. Each `tool` message carries a correlated observation whose `tool_call_id` equals the originating call ID. |
| Provider abstraction | `ModelProvider` | The agent consumes an async `complete(messages)` interface and typed replies. The offline fake and the Chat Completions adapter implement the same contract. |
| Termination and errors | `run_agent()` and `_execute()` | A final answer completes the model interaction. Model or tool budget exhaustion, an elapsed deadline, and provider failures stop the run. Invalid tool proposals and tool failures become safe observations when the agent still has capacity to continue. |

## Code walkthrough

1. `cli.main()` reads the existing environment settings and creates a `ResearchRequest` for the fixed fixture question. The default provider issues a scripted search for `retrieval`.
2. `agent.run_agent()` starts an absolute deadline, counts the first model request, and receives a `ModelReply` containing a `ToolCall`. It checks call ID uniqueness before dispatching a batch.
3. `agent._execute()` checks the tool name against the single allowed function and validates arguments. `tools.search_fixture_papers()` filters the in-memory records by title terms and year and caps the returned rows. The records and author names are original synthetic examples with no external academic source.
4. The agent appends the original reply and a correlated `ToolResult` to the conversation. `OfflineProvider.complete()` reads that result and builds a short answer from its titles. In hosted mode, `_encode_message()` converts these objects to API messages and `_decode_reply()` extracts the next action or answer.
5. The CLI prints operational events and counters. The live smoke keeps provider text, raw arguments, provider call IDs, and private reasoning fields out of the terminal. A completed interaction indicates a final model response. In live mode the smoke also requires a successful observation with the two expected fixtures.

## Reproduce the demo

From the checkout with Python 3.12 and uv 0.13.9:

```sh
export UV_CACHE_DIR="$PWD/.cache/uv"
uv sync --locked
uv run --locked --offline python -m researchpilot.cli
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
```

The offline CLI should print `stop: complete` and `Calls: model=2, tool=1`. The two titles describe fixture rows. Use the handoff for the optional real-model smoke and its approval requirements.

### Reproduced failure case

```sh
MAX_MODEL_CALLS=1 uv run --locked --offline python -m researchpilot.cli
```

The tool returned two fixtures, then the CLI printed `stop: model_limit` and exited 1. The first model call used the entire model budget. A second turn would have been required to consume the observation and produce a final response.

## Independent coding exercise

Write a local pytest case using the fake model and `AsyncMock` from `tests/test_day01.py`. Script a single assistant turn that proposes two allowed calls with different IDs. Return one fixture for the first call and an empty tuple for the second. Assert that the follow-up model sees both observations in order, each with the original ID, and that the run uses two model calls and two tool attempts. Reproduce the default and capped CLI runs yourself, then explain the tradeoff of counting rejected proposals against the tool budget.

## Interview questions

1. **Why validate arguments after passing a JSON schema to the model?** The model returns a proposal across a trust boundary. Local validation rejects malformed or unauthorized input and applies application constraints such as the request's maximum paper count.
2. **What does `tool_call_id` solve?** A model turn may propose several calls to the same function. Matching each result to its specific request keeps successes and errors correctly associated.
3. **Why use an absolute run deadline alongside an HTTP timeout?** The HTTP timeout bounds phases of a single network operation. The run deadline spans all model and tool turns and cancels cooperative asynchronous work when the total budget expires.
