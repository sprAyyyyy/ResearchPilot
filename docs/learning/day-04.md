# Day 4 — MCP over stdio

## What MCP standardizes

Model Context Protocol (MCP) defines how an application discovers and uses tools and other capabilities across a process or service boundary. A **host** owns the user interaction, model, policy, budgets, and one or more connections. An MCP **client** manages one protocol connection on the host's behalf. An MCP **server** implements and advertises capabilities. In this demo the ResearchPilot agent is the host, `MCPAcademicProvider` wraps the client, and `researchpilot.mcp_integration.server` runs in a separate Python process.

| Interface | What crosses the boundary | ResearchPilot example |
|---|---|---|
| Python call | Objects in one process | The server awaits `AcademicProvider.search_papers` |
| REST over HTTP | HTTP methods, resource URIs, status codes and representations | `OpenAlexProvider` reads the fixed OpenAlex Works endpoint |
| MCP over stdio | JSON-RPC messages with versioned methods and schemas | The SDK sends `tools/list` and `tools/call` across subprocess pipes |
| LLM function calling | A model's structured proposal and a host-supplied observation | The fake model proposes a tool call and the registry authorizes it |

JSON-RPC requests carry `jsonrpc`, `id`, `method` and optional `params`. Replies correlate by `id` and carry either `result` or a JSON-RPC `error`. A valid `tools/call` result can carry `isError: true` for a tool-level failure. Notifications carry no request ID and receive no reply. Modern MCP also stamps per-request protocol metadata. The SDK manages serialization and framing. With stdio the host writes to the child's stdin and reads line-delimited JSON-RPC from stdout. Diagnostics belong on stderr.

## Code walkthrough

```mermaid
flowchart LR
    M[Fake model] -->|ToolCall| A[Agent Runtime]
    A --> B[ToolRegistry]
    B --> C[MCPAcademicProvider and SDK client]
    C <-->|JSON-RPC over stdio| D[SDK server subprocess]
    D --> E[Server ToolRegistry]
    E --> F[FixtureProvider or OpenAlexProvider]
    F --> E
    B -->|Typed ToolResult| A
    A -->|Structured observation| M
```

1. `mcp_integration/client.py` uses SDK `Client` in auto mode. On the observed `2026-07-28` connection, `server/discover` established version and capabilities. The SDK can fall back to `initialize` and `notifications/initialized` with handshake-era servers. The explicit legacy test negotiated `2025-11-25`.
2. `mcp_integration/contracts.py` compares both schemas for the two approved tools with locally generated contracts. Extra advertised tools are ignored. Remote descriptions, annotations, instructions and text blocks supply no model policy. The model sees only `tools.ToolRegistry.specifications` generated in the host.
3. `agent.run_agent` checks call IDs and budgets before executing a proposal. `ToolRegistry` intersects search years and caps the paper count, then checks singleton results against the enclosing request. `mcp_integration/server.py` uses its own registry, a single active provider call and a fixed stdio entrypoint.
4. `MCPAcademicProvider._invoke` calls the SDK session directly. This avoids the high-level automatic re-list and retry after a changed header contract. `validate_papers` enforces typed records, canonical identity, result size and provenance. The existing agent receives a `ToolResult` just as it does for in-process tools.
5. The adapter budgets startup plus discovery and each call separately. The agent maintains its own overall deadline while executing. On cancellation the SDK sends a cancellation notification when possible. The SDK context owns the streams and child shutdown. Subprocess tests observe actual process exit and closed streams.

## Run the experiment

```sh
uv sync --locked --extra mcp
uv run --locked --offline --extra mcp python -m researchpilot.mcp_integration.demo
uv run --locked --offline --extra mcp python -m researchpilot.mcp_integration.demo --agent
uv run --locked --offline --extra mcp pytest -q tests/test_day04.py
```

The default fixture mode emits source `synthetic_fixture` with canonical `fixture-*` IDs. The academic mode requires explicit selection and an OpenAlex key. Its tests use a mock HTTP backend in the actual MCP child. The demos above use no external service.

## Sanitized protocol walkthrough

The first child reports only the `tools` capability. Request **1** completed `server/discover`, **2** completed `tools/list`, **3** called `search_papers` and returned two synthetic records, and **4** called `get_paper` and returned `fixture-1`. The client closed the stdio context. In the negative probe child, request **3** produced `unknown_tool`, **4** produced `invalid_arguments`, and **5** produced `tool_failure` for an unknown fixture ID. Each was an MCP tool error. Starting an academic peer without forwarding a key closed its connection during `server/discover`. The demo logs request IDs, methods, approved tool names, status and elapsed time. The agent demo narrows the search to one record from 2023 onward and makes two approved tool calls before producing a final response after three model calls.

Use `pytest -q -s tests/test_day04.py` with the MCP extra to inspect the
legacy handshake and timeout trace. `initialize` is a request with its own
ID. `notifications/initialized` is queued without a request ID.
`notifications/cancelled` carries the original call ID in its parameters.
A notification queued by the SDK and an application timeout are recorded
separately. The timeout test keeps the connection open until the child
confirms that its handler actually stopped.

## Debug example

During implementation, the initial trace wrapper tried to read `SessionMessage.message.root`. The installed v2 SDK hands the stream the concrete `JSONRPCRequest`, so the first discovery failed with an `AttributeError` wrapped by SDK task groups. Reading `SessionMessage.message` directly fixed discovery. A second failure exposed an exception-group boundary during schema rejection. Closing the SDK stack without passing the application's validation exception into it preserved the local `incompatible_tools` error. The subprocess tests now exercise both input and output schema rejection and assert child cleanup.

## Independent exercise

Change the fake model's initial proposal to include a third, unapproved tool without modifying the registry. Predict the local observation and the number of wire requests. Run the demo, then explain why the rejected proposal counts toward the agent's tool budget even though it cannot reach the subprocess. Revert the exercise changes afterward. Reproduce the original demo and explain the tradeoff between strict schema comparison and forward compatibility.

## Interview questions

1. **Who authorizes a tool call?** The host authorizes the model's proposal through its local registry. The server separately enforces its own allowlist and argument validation.
2. **Why put an adapter around the client?** It keeps transport concerns out of the agent and converts validated wire data into the existing provider and `Paper` contracts.
3. **When does a client send `initialize`?** In the legacy handshake path. SDK auto mode probes with `server/discover` first, and a modern connection can proceed using per-request protocol metadata.
4. **What can fail after JSON-RPC reports success?** The tool can return an error result, or a successful tool result can fail shape, identity, provenance or scope checks.
5. **How does a timeout differ from cleanup?** A timeout bounds how long the caller waits and can trigger protocol cancellation. The host must still close the stdio context so the SDK can close pipes, terminate if necessary, and reap the process.

[SDK clients](https://py.sdk.modelcontextprotocol.io/client/) · [v2 migration](https://py.sdk.modelcontextprotocol.io/migration/) · [v2.3.0 release](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.3.0)
