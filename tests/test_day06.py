"""App boundary, local HTTP and Streamlit integration tests."""

import asyncio
import json
import socket
import threading
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID

import httpx
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("streamlit")
pytest.importorskip("chromadb")
pytest.importorskip("mcp")
pytest.importorskip("langgraph")

import mcp.client.stdio  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from markdown_it import MarkdownIt  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

import researchpilot.local_work as native_work_module  # noqa: E402
from researchpilot.application import service as application_service  # noqa: E402
from researchpilot.application import ui  # noqa: E402
from researchpilot.application.api import MAX_BODY_BYTES, create_app  # noqa: E402
from researchpilot.application.fixture import EXAMPLE_QUESTION  # noqa: E402
from researchpilot.application.ledger import InvalidReport, verify_report, verify_run_metrics  # noqa: E402
from researchpilot.application.service import CapacityReached, ResearchService, ResultRepository  # noqa: E402
from researchpilot.config import load_settings  # noqa: E402
from researchpilot.local_work import local_work  # noqa: E402
from researchpilot.mcp_integration.client import MCPAcademicProvider, MCPClientError  # noqa: E402
from researchpilot.research_graph import ResearchRun, run_research  # noqa: E402
from researchpilot.research_report import ResearchReport, Usage  # noqa: E402
from researchpilot.retrieval import ChromaEvidenceStore  # noqa: E402
from researchpilot.schemas import ResearchRequest, SourceIssue  # noqa: E402

PAYLOAD = {"question": EXAMPLE_QUESTION, "max_papers": 2}
REQUEST = ResearchRequest(EXAMPLE_QUESTION, max_papers=2)


@pytest.fixture
def children(monkeypatch):
    spawn = mcp.client.stdio._create_platform_compatible_process
    observed = []

    async def capture(**kwargs):
        child = await spawn(**kwargs)
        observed.append(child)
        assert "OPENALEX_API_KEY" not in kwargs["env"]
        assert "OPENAI_API_KEY" not in kwargs["env"]
        return child

    monkeypatch.setenv("OPENALEX_API_KEY", "parent-only-fixture-marker")
    monkeypatch.setenv("OPENAI_API_KEY", "parent-only-fixture-marker")
    monkeypatch.setattr(mcp.client.stdio, "_create_platform_compatible_process", capture)
    yield observed
    assert observed
    for child in observed:
        assert child.returncode is not None
        assert child.stdin._stream.is_closing()
        assert child.stdout._stream.at_eof()


def test_health_and_offline_swagger():
    with TestClient(create_app()) as client:
        assert client.get("/health").json() == {"status": "ok", "execution": "offline_synthetic"}
        docs = client.get("/docs")
        assert docs.status_code == 200
        assert "/swagger-assets/swagger-ui-bundle.js" in docs.text
        assert "cdn.jsdelivr" not in docs.text
        assert client.get("/swagger-assets/swagger-ui-bundle.js").status_code == 200
        schema = client.get("/openapi.json").json()
        assert schema["paths"]["/research"]["post"]["requestBody"]["required"]


@pytest.mark.parametrize("override", [
    {"question": ""}, {"question": "  "}, {"question": "q" * 1001}, {"question": False},
    {"question": "\ud800"}, {"year_from": 999}, {"year_to": 2101},
    {"year_from": 2025, "year_to": 2020}, {"year_from": "2020"}, {"year_to": True},
    {"max_papers": 0}, {"max_papers": 21}, {"max_papers": 2.0},
    {"api_key": "marker"}, {"mode": "academic"}, {"mode": "live"},
])
def test_rejects_invalid_request(override):
    with TestClient(create_app()) as client:
        payload = json.dumps(PAYLOAD | override).encode()
        reply = client.post("/research", content=payload, headers={"Content-Type": "application/json"})
    assert reply.status_code == 422
    assert reply.json() == {"error": {"code": "invalid_research_request"}}


@pytest.mark.parametrize(("body", "status", "code"), [
    (b'{"question":"\xff"}', 400, "malformed_json"),
    (b'{"question":', 400, "malformed_json"),
    (b'{"question":"first","question":"last"}', 400, "malformed_json"),
    (b'{"question":NaN}', 400, "malformed_json"),
    (b" " * (MAX_BODY_BYTES + 1), 413, "body_too_large"),
])
def test_rejects_bad_body(body, status, code):
    with TestClient(create_app()) as client:
        reply = client.post(
            "/research", content=(body[:8000], body[8000:]), headers={"Content-Type": "application/json"},
        )
    assert reply.status_code == status
    assert reply.json() == {"error": {"code": code}}


def test_unknown_run_and_content_type():
    with TestClient(create_app()) as client:
        assert client.get("/runs/none").status_code == 404
        assert client.get("/runs/none/report").status_code == 404
        assert client.post("/research", data=PAYLOAD).status_code == 415


def test_api_stdio_chroma_exports_and_retention(children):
    paths = []

    def store(path, *args):
        paths.append(path)
        return ChromaEvidenceStore(path, *args)

    service = ResearchService(results=ResultRepository(1), store_factory=store)
    attack_text = "# Lookalike heading\n<script>alert(1)</script>\n![remote](https://example.invalid/img)"
    with TestClient(create_app(service)) as client:
        response = client.post("/research", json=PAYLOAD | {"question": attack_text})
        assert response.status_code == 200
        result = response.json()
        run_id = result["run_id"]
        report = result["report"]
        assert report["status"] == "complete"
        assert report["assessment_source"] == "scripted"
        assert any("synthetic fixture demo" in item for item in report["limitations"])
        assert result["candidate_count"] == result["selected_count"] == 2
        assert result["service_elapsed_ms"] >= result["graph_elapsed_ms"] >= 0
        assert result["usage"] == report["usage"] == {
            "model_calls": 3, "tool_calls": 2, "additional_search_rounds": 0,
        }
        assert result["protocol_trace"][-1]["status"] == "context_closed"
        assert client.get(f"/runs/{run_id}").json() == result
        data = client.get(f"/runs/{run_id}/report?format=json")
        md = client.get(f"/runs/{run_id}/report")
        assert client.get(f"/runs/{run_id}/report?format=unapproved").status_code == 422
        assert data.json() == report
        assert data.headers["Content-Disposition"] == f'attachment; filename="researchpilot-{run_id}.json"'
        assert md.headers["Content-Disposition"] == f'attachment; filename="researchpilot-{run_id}.md"'
        assert md.text.startswith("# ResearchPilot report\n")
        for line in attack_text.splitlines():
            assert f"\n    {line}\n" in md.text
        for evidence in report["evidence"]:
            assert evidence["excerpt"] in md.text
            assert evidence["evidence_id"] in md.text
            assert evidence["access_level"] == "synthetic"
        assert all(claim["claim_id"] in md.text for claim in report["findings"])
        rendered = MarkdownIt().render(md.text)
        assert "<script>" not in rendered and "<img" not in rendered and "<a " not in rendered
        assert "<h1>Lookalike heading" not in rendered
        assert b"parent-only-fixture-marker" not in response.content

        response = client.post("/research", json=PAYLOAD | {"mode": "partial"})
        assert response.status_code == 200
        partial = response.json()
        assert partial["run_id"] != run_id
        assert partial["report"]["status"] == "partial"
        assert partial["report"]["missing_subquestions"] == ["q2"]
        assert len(partial["report"]["evidence"]) == 1
        assert partial["report"]["findings"][0]["claim_id"] == report["findings"][0]["claim_id"]
        assert partial["usage"]["additional_search_rounds"] == 2
        assert client.get(f"/runs/{run_id}").status_code == 404
    assert paths[0] != paths[1]
    assert all(not path.exists() for path in paths)
    assert len(children) == 2


def test_provider_failure_is_safe_failed_outcome():
    class Unavailable(MCPAcademicProvider):
        @asynccontextmanager
        async def connect(self):
            raise MCPClientError("private provider diagnostic")
            yield

    with TestClient(create_app(ResearchService(provider_factory=Unavailable))) as client:
        response = client.post("/research", json=PAYLOAD)
    assert response.status_code == 200
    result = response.json()
    assert result["report"]["status"] == "failed"
    assert result["report"]["termination"] == "provider_error"
    assert result["usage"]["model_calls"] == 0
    assert "private provider diagnostic" not in response.text


def test_initialization_exception_is_sanitized():
    def broken_store(*_args):
        raise RuntimeError("private native error")

    with TestClient(create_app(ResearchService(store_factory=broken_store))) as client:
        for _ in range(2):
            reply = client.post("/research", json=PAYLOAD)
            assert reply.status_code == 500
            assert reply.json() == {"error": {"code": "research_execution_error"}}


def test_report_boundary_rejects_inconsistent_ledger(children):
    async def runner(request, dependencies, settings):
        run = await run_research(request, dependencies, settings)
        report = run.report
        claim, *other_claims = report.findings
        evidence, *other_evidence = report.evidence

        def claim_variant(**updates):
            return replace(report, findings=(replace(claim, **updates), *other_claims))

        invalid = (
            claim_variant(subquestion_id="q9"),
            claim_variant(text=""),
            claim_variant(assessment="fabricated"),
            claim_variant(evidence_ids=("fabricated",)),
            claim_variant(evidence_ids=()),
            claim_variant(evidence_ids=claim.evidence_ids * 2),
            replace(report, references=()),
            replace(report, references=(replace(report.references[0], doi="10.1234/fake"), *report.references[1:])),
            replace(report, references=(replace(report.references[0], title="Fabricated reference"), *report.references[1:])),
            replace(report, source_issues=(SourceIssue(evidence.paper_id, "retracted"),)),
            replace(report, evidence=(replace(evidence, start=evidence.start + 1), *other_evidence)),
            replace(report, evidence=(evidence, *report.evidence)),
            replace(report, findings=(claim, *report.findings)),
            replace(report, missing_subquestions=("q2",)),
            replace(report, status="partial"),
        )
        for changed in invalid:
            with pytest.raises(ValueError):
                verify_report(changed, request, dependencies.store)
        with pytest.raises(InvalidReport):
            verify_report(report, request, None)
        return replace(run, report=invalid[3])

    with TestClient(create_app(ResearchService(runner=runner))) as client:
        response = client.post("/research", json=PAYLOAD)
        assert response.status_code == 500
        assert response.json() == {"error": {"code": "research_execution_error"}}
    assert len(children) == 1


def test_admission_timeout_and_cancellation_cleanup(children):
    async def exercise():
        active = asyncio.Event()
        directories = []

        def store(path, *args):
            directories.append(path)
            return ChromaEvidenceStore(path, *args)

        async def runner(request, dependencies, settings):
            async def hang(_messages):
                active.set()
                await asyncio.Future()

            dependencies.model.complete = hang
            return await run_research(request, dependencies, settings)

        settings = replace(load_settings({}), run_timeout_seconds=2)
        service = ResearchService(store_factory=store, runner=runner, settings=settings)
        first = asyncio.create_task(service.research(REQUEST, "normal"))
        await asyncio.wait_for(active.wait(), 10)
        with pytest.raises(CapacityReached):
            await service.research(REQUEST, "normal")
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert not directories[0].exists()
        assert children[0].returncode is not None
        result = await service.research(REQUEST, "partial")
        assert result.run.report.status == "failed"
        assert result.run.report.termination == "deadline"
        assert result.run.report.usage.model_calls == 1
        assert not directories[1].exists()

    asyncio.run(exercise())


def test_cancellation_drains_native_index_call(children):
    started = threading.Event()
    finished = threading.Event()

    async def runner(_request, dependencies, _settings):
        def native_work():
            started.set()
            sleep(0.1)
            assert not dependencies.store._client._closed
            finished.set()

        await local_work(native_work)
        await asyncio.Future()

    async def exercise():
        service = ResearchService(runner=runner)
        task = asyncio.create_task(service.research(REQUEST, "normal"))
        assert await asyncio.wait_for(asyncio.to_thread(started.wait, 10), 11)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert finished.is_set()

    asyncio.run(exercise())


@contextmanager
def live_server(app, listener):
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = monotonic() + 10
        while not server.started and thread.is_alive() and monotonic() < deadline:
            sleep(0.02)
        assert server.started
        yield
    finally:
        server.should_exit = True
        thread.join(10)
        assert not thread.is_alive()


@pytest.fixture
def localhost_api(monkeypatch):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        with live_server(create_app(), listener):
            port = listener.getsockname()[1]
            monkeypatch.setenv("RESEARCHPILOT_API_PORT", str(port))
            yield f"http://127.0.0.1:{port}"


def test_streamlit_localhost_http_integration(localhost_api, monkeypatch):
    assert httpx.get(f"{localhost_api}/health", trust_env=False).status_code == 200
    app = AppTest.from_file(Path(ui.__file__), default_timeout=20).run()
    assert not app.exception
    attack = "<script>alert('fixture')</script>"
    app.text_area[0].set_value(attack)
    app.button[0].click().run()
    assert not app.exception
    assert app.success[0].value == "Complete"
    assert any(item.value == attack for item in app.text)
    assert any("ranked" in item.value for item in app.code)
    assert len(app.get("download_button")) == 2
    result, md, data = app.session_state["result"]
    assert result["report"] == json.loads(data)
    assert attack.encode() in md
    app.run()
    assert app.session_state["result"][0]["run_id"] == result["run_id"]
    app.selectbox[0].select("partial")
    app.button[0].click().run()
    assert not app.exception
    assert any(item.value == "Partial" for item in app.warning)
    assert app.session_state["result"][0]["run_id"] != result["run_id"]
    app.text_area[0].set_value("")
    app.button[0].click().run()
    assert app.error[0].value == "Check the question, publication years and source limit."

    actual_client = httpx.Client

    def expire_download(request):
        if request.url.path.endswith("/report"):
            return httpx.Response(404, json={"error": {"code": "unknown_run"}})
        with actual_client(trust_env=False) as client:
            return client.send(request)

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: actual_client(
        transport=httpx.MockTransport(expire_download), **kwargs,
    ))
    app.text_area[0].set_value(EXAMPLE_QUESTION)
    app.button[0].click().run()
    assert app.error[0].value == "This run is no longer stored. Submit the fixture again to download its report."
    assert not app.get("download_button")


@pytest.mark.parametrize(("response", "notice"), [
    (httpx.Response(200, text="bad JSON"), "The local API returned unexpected data."),
    (httpx.Response(429, json={"error": {"code": "research_capacity_reached"}}),
     "The API is busy. Try again after the current run completes."),
    (httpx.ConnectError("private error"), "The local API is unavailable or the report download failed."),
    (httpx.ReadTimeout("private error"), "The API request timed out."),
])
def test_streamlit_safe_error_handling(monkeypatch, response, notice):
    actual_client = httpx.Client

    def reply(_request):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: actual_client(
        transport=httpx.MockTransport(reply), **kwargs,
    ))
    app = AppTest.from_file(Path(ui.__file__), default_timeout=10).run()
    app.button[0].click().run()
    assert not app.exception
    assert app.error[0].value == notice


def test_http_admission_and_disconnect_cleanup(children):
    entered = threading.Event()
    cancelled = threading.Event()

    async def runner(_request, _dependencies, _settings):
        entered.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    app = create_app(ResearchService(runner=runner))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        with live_server(app, listener):
            port = listener.getsockname()[1]
            with socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
                payload = json.dumps(PAYLOAD).encode()
                connection.sendall((
                    "POST /research HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(payload)}\r\n\r\n"
                ).encode() + payload)
                assert entered.wait(10)
                result = httpx.post(f"http://127.0.0.1:{port}/research", json=PAYLOAD, trust_env=False)
                assert result.status_code == 429
                assert result.json() == {"error": {"code": "research_capacity_reached"}}
            assert cancelled.wait(5)
    assert len(children) == 1
    assert children[0].returncode is not None


def test_http_stays_responsive_while_cancelled_native_work_drains(children, monkeypatch):
    entered = threading.Event()
    draining = threading.Event()
    release = threading.Event()
    worker_checked = threading.Event()
    request_finished = threading.Event()
    stores = []
    workers = []
    owner = []
    executor_type = native_work_module.ThreadPoolExecutor

    class ObservedExecutor(executor_type):
        def shutdown(self, *args, **kwargs):
            draining.set()
            super().shutdown(*args, **kwargs)

    monkeypatch.setattr(native_work_module, "ThreadPoolExecutor", ObservedExecutor)

    def store_factory(path, *args):
        store = ChromaEvidenceStore(path, *args)
        stores.append((path, store))
        return store

    async def runner(request, dependencies, settings):
        if owner:
            return await run_research(request, dependencies, settings)

        def native():
            workers.append(threading.current_thread())
            entered.set()
            if release.wait(15) and stores[0][0].is_dir() and dependencies.store._collection.count() == 0:
                worker_checked.set()

        owner.append((asyncio.get_running_loop(), asyncio.current_task()))
        await local_work(native)
        raise AssertionError("Disconnected research continued")

    app = create_app(ResearchService(store_factory=store_factory, runner=runner))

    async def observe_disconnected_request(scope, receive, send):
        try:
            await app(scope, receive, send)
        finally:
            if (b"x-test-disconnect", b"yes") in scope.get("headers", ()):
                request_finished.set()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        with live_server(observe_disconnected_request, listener):
            port = listener.getsockname()[1]
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5, trust_env=False) as client:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
                        body = json.dumps(PAYLOAD).encode()
                        connection.sendall((
                            "POST /research HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
                            f"X-Test-Disconnect: yes\r\nContent-Length: {len(body)}\r\n\r\n"
                        ).encode() + body)
                        assert entered.wait(10)
                    assert draining.wait(10)
                    loop, task = owner[0]
                    loop.call_soon_threadsafe(task.cancel)
                    assert client.get("/health").status_code == 200
                    loop.call_soon_threadsafe(task.cancel)
                    assert client.post("/research", json=PAYLOAD).status_code == 429
                    assert not request_finished.is_set()
                    path, store = stores[0]
                    assert path.is_dir() and not store._client._closed
                    assert children[0].returncode is not None
                finally:
                    release.set()
                assert request_finished.wait(10)
                assert worker_checked.is_set()
                assert task.cancelled()
                assert not workers[0].is_alive()
                assert store._client._closed and not path.exists()
                assert client.post("/research", json=PAYLOAD).status_code == 200


@pytest.mark.parametrize(("field", "value"), [
    ("model_calls", True), ("model_calls", -1), ("model_calls", 3),
    ("tool_calls", 1.5), ("tool_calls", 4),
    ("additional_search_rounds", 3), ("additional_search_rounds", -1),
    ("candidate_count", True), ("candidate_count", 21), ("candidate_count", 0),
    ("selected_count", False), ("selected_count", 3),
    ("elapsed_ms", float("nan")), ("elapsed_ms", -1), ("elapsed_ms", 11),
    ("service_ms", float("inf")), ("service_ms", -1),
])
def test_final_metrics_reject_malformed_values(field, value):
    settings = load_settings({"MAX_MODEL_CALLS": "2", "MAX_TOOL_CALLS": "3", "MAX_RESEARCH_RETRIES": "4"})
    report = ResearchReport(
        REQUEST.question, "partial", (), (), "scripted", (), (), (), (), (), Usage(2, 3, 2), "search_limit",
    )
    run = ResearchRun(report, (), 1, 1, 10)
    service_ms = 10
    if field in ("model_calls", "tool_calls", "additional_search_rounds"):
        run = replace(run, report=replace(report, usage=replace(report.usage, **{field: value})))
    elif field == "service_ms":
        service_ms = value
    else:
        run = replace(run, **{field: value})
    with pytest.raises(InvalidReport):
        verify_run_metrics(run, REQUEST, settings, service_ms)


def test_metrics_publication_rejects_ledger_count_and_accepts_reserved_sources(monkeypatch):
    run_id = UUID(int=1)
    monkeypatch.setattr(application_service, "uuid4", lambda: run_id)
    selected_count = 0

    async def runner(request, dependencies, settings):
        run = await run_research(request, dependencies, settings)
        return replace(run, candidate_count=2, selected_count=selected_count)

    with TestClient(create_app(ResearchService(runner=runner))) as client:
        response = client.post("/research", json={**PAYLOAD, "mode": "partial"})
        assert response.status_code == 500
        assert response.json() == {"error": {"code": "research_execution_error"}}
        assert client.get(f"/runs/{run_id.hex}").status_code == 404
        for format in ("json", "markdown"):
            assert client.get(f"/runs/{run_id.hex}/report", params={"format": format}).status_code == 404

        selected_count = 2
        response = client.post("/research", json={**PAYLOAD, "mode": "partial"})
        assert response.status_code == 200
        result = response.json()
        assert result["report"]["status"] == "partial"
        assert len(result["report"]["references"]) == 1 < result["selected_count"]
