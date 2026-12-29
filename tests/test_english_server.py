"""Offline HTTP request/response tests with a real worker thread and no network."""

import io
import json
import threading
from http.client import HTTPResponse
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def app(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import engine, english, server

    workbench = server.Workbench.__new__(server.Workbench)
    workbench.guard = threading.Lock()
    workbench.runs = {}
    workbench.host = "127.0.0.1:8765"
    workbench.origin = f"http://{workbench.host}"
    workbench.token = "offline-test"
    workers = []

    def worker(**kwargs):
        workers.append(threading.Thread(**kwargs))
        return workers[-1]

    def request(path, body=None, **headers):
        data = b"" if body is None else json.dumps(body).encode()
        method = "GET" if body is None else "POST"
        fields = {"Host": workbench.host, "Origin": workbench.origin,
                  "X-Research-Token": workbench.token, "Content-Type": "application/json",
                  "Content-Length": str(len(data)), **headers}
        head = [f"{method} {path} HTTP/1.1", *(f"{k}: {v}" for k, v in fields.items()), "", ""]
        wire = "\r\n".join(head).encode() + data
        output = io.BytesIO()
        conn = SimpleNamespace(makefile=lambda *_: io.BytesIO(wire), sendall=output.write,
                               settimeout=lambda _: None)
        server.Handler(conn, ("127.0.0.1", 1234), workbench)
        response = HTTPResponse(SimpleNamespace(makefile=lambda *_: io.BytesIO(output.getvalue())))
        response.begin()
        return response

    def submit(**options):
        response = request("/api/run", {"question": "阅读习惯", **options})
        assert response.status == 202
        return json.loads(response.read())["id"]

    def wait():
        workers[-1].join(3)
        assert not workers[-1].is_alive()

    report = dict(title="原文", question="研究问题", summary="摘要 [1]", generated_at="2026-01-01",
                  elapsed=1, queries=[], sections=[dict(heading="结论", points=[dict(text="观点", refs=[1])])],
                  sources=[dict(n=1, title="Original paper", location="摘要", kind="类型",
                                comment="解读", quote="Quoted text")])
    translations = {"原文": "Review", "研究问题": "Question", "摘要 [1]": "Summary [1]",
                    "结论": "Conclusion", "观点": "Example point", "类型": "Type", "解读": "Comment"}
    monkeypatch.setattr(engine, "model", lambda _, batch, deadline: {k: translations[v] for k, v in batch.items()})
    monkeypatch.setattr(server, "threading", SimpleNamespace(Thread=worker))
    monkeypatch.setattr(server, "investigate", lambda *args, **kwargs: report)
    return SimpleNamespace(request=request, submit=submit, wait=wait, report=report, english=english,
                           snapshot=workbench.snapshot, workers=workers, server=server)


@pytest.mark.parametrize("automatic", [True, False])
def test_chinese_readable_while_english_runs_once(app, automatic, monkeypatch):
    ready, release = threading.Event(), threading.Event()
    translate_review = app.english.translate

    def translate(doc, log):
        doc["sources"][0]["title"] = "isolated copy"
        log("翻译进度")
        ready.set()
        assert release.wait(5)
        doc["sources"][0]["title"] = "Original paper"
        return translate_review(doc, log)

    monkeypatch.setattr(app.english, "translate", translate)
    job = app.submit(**({"english": True} if automatic else {}))
    api = f"/api/run/{job}"
    file = f"/download/{job}/report"
    if not automatic:
        app.wait()
        assert app.snapshot(job)["english_status"] == "idle"
        assert app.request(api + "/english", {}).status == 202
    try:
        assert ready.wait(3)
        state = json.loads(app.request(api).read())
        assert state["status"] == "done" and state["english_status"] == "running"
        assert state["report"]["sources"][0]["title"] == "Original paper"
        assert "english" not in state["report"]
        assert "原文" in app.request(file + ".md").read().decode()
        assert app.request(file + "-en.md").status == 409
        assert app.request(api + "/english", {}).status == 409
        assert app.request("/api/run", {"question": "next"}).status == 409
    finally:
        release.set()
        app.wait()
    done = app.snapshot(job)
    assert done["english_status"] == "done" and done["english_error"] == ""
    projection = done["report"]["english"]
    assert done["report"] == {**app.report, "english": projection}
    assert projection["title"] == "Review" and projection["model_calls"] == 1
    assert "english" not in app.report
    assert any(event["message"] == "翻译进度" for event in done["events"])
    assert app.request(api + "/english", {}).status == 409
    assert len(app.workers) == (1 if automatic else 2)
    assert json.loads(app.request(file + ".json").read())["english"] == projection
    assert app.request(file + "-en.csv").status == 404
    for ext in ["md", "html"]:
        response = app.request(file + "-en." + ext)
        text = response.read().decode()
        assert response.status == 200 and "Review" in text
        assert all(t in text for t in ("Example point", "Quoted text", "Original paper", "#ref-1"))
        assert response.getheader("Content-Disposition") == (
            f'attachment; filename="ResearchPilot-report-en.{ext}"'
        )


def test_translation_failure_can_retry_without_repeating_research(app, monkeypatch):
    def fail(doc, log):
        raise ValueError("untrusted diagnostic")

    with monkeypatch.context() as patch:
        patch.setattr(app.english, "translate", fail)
        job = app.submit(english=True)
        app.wait()
    state = app.snapshot(job)
    assert state["status"] == "done" and state["english_status"] == "error"
    assert state["english_error"] and "untrusted diagnostic" not in str(state)
    assert state["report"] == app.report
    assert app.request(f"/api/run/{job}/english", {}).status == 202
    app.wait()
    assert app.snapshot(job)["report"]["english"]["title"] == "Review"
    assert app.snapshot(job)["english_error"] == ""


def test_no_sources_and_invalid_requests_never_trigger_translation(app):
    for option in ("true", 1, None):
        assert app.request("/api/run", {"question": "Q", "english": option}).status == 400
    app.report["sources"].clear()
    job = app.submit(english=True)
    app.wait()
    path = f"/api/run/{job}/english"
    state = app.snapshot(job)
    assert state["status"] == "done" and state["english_status"] == "error"
    assert state["english_error"] and "english" not in state["report"]
    assert app.request(path, {}).status == 409
    assert app.request(path, {}, **{"X-Research-Token": "wrong"}).status == 403
    assert app.request(path, {}, Origin="https://example.org").status == 403
    assert app.request(path, {}, **{"Content-Type": "text/plain"}).status == 400
    assert app.request(path, {"report": {}}).status == 400
    assert app.request(f"/api/run/{'z' * 32}/english", {}).status == 404
    assert len(app.workers) == 1


def test_manual_translation_waits_for_other_research_and_recovers_from_start_failure(app, monkeypatch):
    first = app.submit()
    app.wait()
    path = f"/api/run/{first}/english"
    ready, release = threading.Event(), threading.Event()

    def investigate(*args, **kwargs):
        ready.set()
        assert release.wait(5)
        return app.report

    def fail_start(**kwargs):
        raise RuntimeError("cannot start thread")

    monkeypatch.setattr(app.server, "investigate", investigate)
    next_job = app.submit()
    try:
        assert ready.wait(3)
        assert app.request(path, {}).status == 409
        assert app.request(f"/api/run/{next_job}/english", {}).status == 409
        assert len(app.workers) == 2
    finally:
        release.set()
        app.wait()
    with monkeypatch.context() as patch:
        patch.setattr(app.server.threading, "Thread", fail_start)
        assert app.request(path, {}).status == 503
    assert app.snapshot(first)["english_status"] == "error"
    assert app.request(path, {}).status == 202
    app.wait()
    assert app.snapshot(first)["english_status"] == "done"
    assert app.snapshot(next_job)["english_status"] == "idle"
