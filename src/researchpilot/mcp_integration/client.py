"""Bounded subprocess client and typed academic provider adapter."""

import asyncio
import logging
import math
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from mcp import Client, MCPError, StdioServerParameters, stdio_client, types
from mcp_types.version import KNOWN_PROTOCOL_VERSIONS

from ..academic import openalex_id
from ..academic_accounting import read_accounting
from ..academic_http import ACADEMIC_HTTP_ENV
from ..documents import validate_paper_id
from ..schemas import ACADEMIC_FATAL_CODES, FatalAcademicError, Paper
from ..tools import SearchArguments
from .contracts import APPROVED, GET, SEARCH, Mode, approved_tools, registry_for, validate_discovery, validate_papers

_MODULE = "researchpilot.mcp_integration.server"
_FICTIONAL_MODULE = "researchpilot.mcp_integration._fictional_academic_peer"
_METHODS = frozenset({"server/discover", "initialize", "tools/list", "tools/call"})
_quiet_sdk = ContextVar("quiet_researchpilot_mcp_sdk", default=False)


def _safe_sdk_log(_record: logging.LogRecord) -> bool:
    return not _quiet_sdk.get()


class MCPClientError(Exception):
    """Fixed local diagnostic. Wire errors and tool content stay private."""


@dataclass(frozen=True, slots=True)
class ProtocolEvent:
    method: str
    tool: str | None
    request_id: int | None
    status: str
    elapsed_ms: float


class _Trace:
    def __init__(self) -> None:
        self.events: list[ProtocolEvent] = []
        self.pending: dict = {}
        self.academic_http_accounting: dict | None = None

    def sent(self, message) -> None:
        if isinstance(message, types.JSONRPCRequest) and message.method in _METHODS:
            name = (message.params or {}).get("name")
            tool = name if isinstance(name, str) and name in APPROVED else None
            self.pending[message.id] = (message.method, tool, monotonic())

    def notification_written(self, message) -> None:
        if not isinstance(message, types.JSONRPCNotification):
            return
        if message.method == "notifications/initialized":
            self.add(message.method, "queued")
        elif message.method == "notifications/cancelled":
            request_id = (message.params or {}).get("requestId")
            self.finish(request_id, "cancel_requested")
            self.add(message.method, "queued", request_id=request_id if type(request_id) is int else None)

    def received(self, message) -> None:
        if isinstance(message, types.JSONRPCError):
            self.finish(message.id, "rpc_error")
        elif isinstance(message, types.JSONRPCResponse):
            self.finish(message.id, "tool_error" if message.result.get("isError") is True else "ok")

    def finish(self, request_id, status: str) -> None:
        if isinstance(request_id, (str, int)) and (entry := self.pending.pop(request_id, None)) is not None:
            method, tool, start = entry
            self.add(method, status, start, tool, request_id if type(request_id) is int else None)

    def add(self, method: str, status: str, start: float | None = None, tool=None, request_id=None) -> None:
        # Bounded trace; keep a window of recent operations in long-running hosts.
        if len(self.events) >= 128:
            del self.events[0]
        elapsed = round((monotonic() - start) * 1000, 2) if start is not None else 0.0
        self.events.append(ProtocolEvent(method, tool, request_id, status, elapsed))


class _TracedWriter:
    def __init__(self, stream, trace: _Trace) -> None:
        self.stream = stream
        self.trace = trace

    async def send(self, item) -> None:
        self.trace.sent(item.message)
        await self.stream.send(item)
        self.trace.notification_written(item.message)

    async def aclose(self) -> None:
        await self.stream.aclose()

    async def __aenter__(self):
        await self.stream.__aenter__()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.stream.__aexit__(*exc)


class _TracedReader:
    def __init__(self, stream, trace: _Trace) -> None:
        self.stream = stream
        self.trace = trace

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await anext(self.stream)
        if not isinstance(item, Exception):
            self.trace.received(item.message)
        return item

    async def receive(self):
        item = await self.stream.receive()
        if not isinstance(item, Exception):
            self.trace.received(item.message)
        return item

    async def aclose(self) -> None:
        await self.stream.aclose()

    async def __aenter__(self):
        await self.stream.__aenter__()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.stream.__aexit__(*exc)


@dataclass(frozen=True, slots=True)
class _FictionalAcademicStdio:
    request_log: Path
    epoch_journal: Path

    def arguments(self, path: Path) -> list[str]:
        return ["-I", "-m", _FICTIONAL_MODULE, str(self.request_log), "review_experimental",
                str(path), str(self.epoch_journal)]


@asynccontextmanager
async def _transport(
    mode: Mode, trace: _Trace, accounting_path: Path | None = None, *,
    fictional: _FictionalAcademicStdio | None = None,
):
    env = {}
    if mode == "academic" and fictional is None:
        env = {name: os.environ[name] for name in ACADEMIC_HTTP_ENV if name in os.environ}
        env["OPENALEX_API_KEY"] = os.environ.get("OPENALEX_API_KEY", "").strip()
    args = ["-I", "-m", _MODULE, "--mode", mode]
    # The SDK merges its OS-only environment allowlist. Never surface raw child stderr.
    if mode == "academic":
        with TemporaryDirectory(prefix="researchpilot-academic-") as directory:
            path = accounting_path if accounting_path is not None else Path(directory) / "requests.log"
            path.touch(mode=0o600, exist_ok=False)
            args += ["--accounting", str(path)]
            if accounting_path is not None:
                fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                args.append("--durable-accounting")
            if fictional is not None:
                args = fictional.arguments(path)
            params = StdioServerParameters(command=sys.executable, args=args, env=env)
            try:
                async with stdio_client(params, errlog=subprocess.DEVNULL) as (reader, writer):
                    yield _TracedReader(reader, trace), _TracedWriter(writer, trace)
            finally:
                trace.academic_http_accounting = read_accounting(path)
    else:
        params = StdioServerParameters(command=sys.executable, args=args, env=env)
        async with stdio_client(params, errlog=subprocess.DEVNULL) as (reader, writer):
            yield _TracedReader(reader, trace), _TracedWriter(writer, trace)


def _error_code(exc: Exception, fallback: str) -> str:
    if isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
        nested = exc.exceptions[0]
        if isinstance(nested, Exception):
            return _error_code(nested, fallback)
    if isinstance(exc, TimeoutError) or (isinstance(exc, MCPError) and exc.code == types.REQUEST_TIMEOUT):
        return "timeout"
    if isinstance(exc, MCPError) and exc.code == types.CONNECTION_CLOSED:
        return "connection_closed"
    return fallback


class MCPAcademicProvider:
    """One approved stdio connection, usable as an AcademicProvider inside its context."""

    def __init__(
        self, mode: Mode = "synthetic", *, connect_timeout: float = 5, request_timeout: float = 10,
        accounting_path: Path | None = None,
    ) -> None:
        if mode not in ("synthetic", "academic"):
            raise ValueError("Invalid paper mode")
        if any(not math.isfinite(value) or not 0 < value <= 60 for value in (connect_timeout, request_timeout)):
            raise ValueError("MCP timeout must be positive and at most 60 seconds")
        self._fictional: _FictionalAcademicStdio | None = None
        self._mode = mode
        self._accounting_path = accounting_path
        self._connect_timeout = connect_timeout
        self._request_timeout = request_timeout
        self._trace = _Trace()
        self._client: Client | None = None
        self._active = False
        self._call_lock = asyncio.Lock()
        self.protocol_version: str | None = None
        self.capabilities: tuple[str, ...] = ()

    @staticmethod
    def offline_fixture(*, accounting_path: Path, request_log: Path, epoch_journal: Path) -> "MCPAcademicProvider":
        """Construct the fixed fictional stdio peer with durable mock HTTP accounting."""
        provider = MCPAcademicProvider("academic", accounting_path=accounting_path)
        provider._fictional = _FictionalAcademicStdio(request_log, epoch_journal)
        return provider

    def uses_offline_fixture(self, accounting_path: Path, epoch_journal: Path) -> bool:
        return (
            type(self._fictional) is _FictionalAcademicStdio
            and self._accounting_path == accounting_path
            and self._fictional.epoch_journal == epoch_journal
        )

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def trace(self) -> tuple[ProtocolEvent, ...]:
        return tuple(self._trace.events)

    @property
    def academic_http_accounting(self) -> dict | None:
        return self._trace.academic_http_accounting

    @asynccontextmanager
    async def connect(self) -> AsyncIterator["MCPAcademicProvider"]:
        if self._active:
            raise MCPClientError("already_connected")
        if self.mode == "academic" and self._fictional is None and not os.environ.get("OPENALEX_API_KEY", "").strip():
            raise MCPClientError("academic_key_required")
        self._active = True
        self.protocol_version = None
        self.capabilities = ()
        for name, logger in logging.Logger.manager.loggerDict.copy().items():
            if name.startswith("mcp.") and isinstance(logger, logging.Logger):
                logger.addFilter(_safe_sdk_log)
        token = _quiet_sdk.set(True)
        if self._fictional is not None:
            transport = _transport(self.mode, self._trace, self._accounting_path, fictional=self._fictional)
        elif self._accounting_path is not None:
            transport = _transport(self.mode, self._trace, self._accounting_path)
        else:
            transport = _transport(self.mode, self._trace)
        client = Client(transport, cache=None, read_timeout_seconds=self._request_timeout)
        started = monotonic()
        stack = AsyncExitStack()
        try:
            try:
                async with asyncio.timeout(self._connect_timeout):
                    await stack.enter_async_context(client)
                    await self._discover(client)
            except (MCPClientError, FatalAcademicError):
                raise
            except Exception as exc:
                raise MCPClientError(_error_code(exc, "connection_failed")) from None
            self._client = client
            self._trace.add("connect", "ok", started)
            yield self
        finally:
            self._client = None
            try:
                # Unwind SDK task groups in their owning task, without passing caller exceptions into them.
                await stack.aclose()
            finally:
                self._active = False
                for request_id in tuple(self._trace.pending):
                    self._trace.finish(request_id, "closed")
                self._trace.add("stdio", "context_closed", started)
                _quiet_sdk.reset(token)

    async def _discover(self, client: Client) -> None:
        capabilities = client.server_capabilities
        if client.protocol_version not in KNOWN_PROTOCOL_VERSIONS or capabilities.tools is None:
            raise MCPClientError("incompatible_server")
        reply = await client.list_tools()
        failure = (reply.meta or {}).get("researchpilot/academic_failure")
        if self.mode == "academic" and isinstance(failure, str) and failure in ACADEMIC_FATAL_CODES:
            raise FatalAcademicError(failure)
        try:
            validate_discovery(reply, approved_tools(registry_for(self, self.mode)))
        except ValueError:
            raise MCPClientError("incompatible_tools") from None
        self.protocol_version = client.protocol_version
        self.capabilities = tuple(
            name for name in sorted(type(capabilities).model_fields) if getattr(capabilities, name) is not None
        )

    async def _invoke(self, name: str, arguments: dict) -> object:
        if name not in APPROVED:
            raise MCPClientError("unknown_tool")
        if self._client is None:
            raise MCPClientError("not_connected")
        started = monotonic()
        try:
            async with asyncio.timeout(self._request_timeout), self._call_lock:
                # Session API avoids auto-relisting and executing against a changed schema.
                result = await self._client.session.call_tool(name, arguments)
        except asyncio.CancelledError:
            self._trace.add("invoke", "cancelled_locally", started, name)
            raise
        except Exception as exc:
            code = _error_code(exc, "protocol_error")
            self._trace.add("invoke", code, started, name)
            raise MCPClientError(code) from None
        if result.is_error:
            if self.mode == "academic" and len(result.content) == 1 and isinstance(result.content[0], types.TextContent):
                failure = result.content[0].text
                if failure in ACADEMIC_FATAL_CODES:
                    self._trace.add("invoke", failure, started, name)
                    raise FatalAcademicError(failure)
            raise MCPClientError("tool_error")
        return result.structured_content

    def _validate(self, value: object, **scope) -> tuple[Paper, ...]:
        try:
            return validate_papers(value, self.mode, **scope)
        except (ValueError, TypeError, RecursionError):
            raise MCPClientError("invalid_result") from None

    async def search_papers(
        self, query: str, year_from: int | None = None, year_to: int | None = None, limit: int = 5,
    ) -> tuple[Paper, ...]:
        try:
            args = SearchArguments(query, limit, year_from, year_to)
        except ValueError:
            raise MCPClientError("invalid_arguments") from None
        scope = {"year_from": args.year_from or 1000, "year_to": args.year_to or 2100, "limit": args.limit}
        value = await self._invoke(SEARCH, {"query": args.query, **scope})
        return self._validate(value, **scope)

    async def get_paper(self, paper_id: str) -> Paper:
        try:
            if self.mode == "academic":
                paper_id = f"openalex:{openalex_id(paper_id)}"
            validate_paper_id(paper_id, self.mode)
        except (ValueError, TypeError):
            raise MCPClientError("invalid_arguments") from None
        value = await self._invoke(GET, {"paper_id": paper_id})
        return self._validate(value, paper_id=paper_id)[0]
