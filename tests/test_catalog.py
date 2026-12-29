"""Fictional Europe PMC pages, with no network or model use."""
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


def med(pid, **fields):
    return {"pmid": str(pid), "source": "MED", "title": f"Fictional title {pid}", **fields}


def page(total, rows, cursor=None):
    return httpx.Response(200, json={
        "hitCount": total, "resultList": {"result": rows}, "nextCursorMark": cursor,
    })


@pytest.fixture
def run_pages(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review.catalog import Catalog
    # Avoid wall-clock delays for rate limits and retry backoff.
    clock = SimpleNamespace(now=time.monotonic())

    def advance(seconds):
        clock.now += seconds

    monkeypatch.setattr("live_review.catalog.time", SimpleNamespace(monotonic=lambda: clock.now, sleep=advance))

    def run(responses, queries, *, remaining=60):
        requests, events = [], []
        queue = iter(responses)

        def handler(request):
            assert str(request.url).split("?")[0] == "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
            requests.append(request.url.params)
            return next(queue)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            db = Catalog(client, clock.now + remaining, events.append)
            db.collect(queries)
        return db, requests, events
    return run


def test_paging_identity_and_title_only_records(run_pages):
    db, calls, _ = run_pages([
        page(4, [med(1, doi="10.1234/Ab"), med(2, pubTypeList={"pubType": ["Preprint"]})], "A+/=="),
        page(4, [med(3, abstractText="Short summary."), med(4, pubTypeList={"pubType": ["Retracted Publication"]})]),
        page(4, [med(1), med(5, doi="10.1234/ab"), med(3), med(6, isRetracted="Y")]),
    ], ["TITLE:novel", "other"])
    assert [c["cursorMark"] for c in calls] == ["*", "A+/==", "*"]
    assert calls[0]["query"] == "(TITLE:novel) AND SRC:MED"
    assert calls[0]["pageSize"] == "50" and calls[0]["resultType"] == "core"
    assert list(db.papers) == ["1", "2", "3"]
    assert db.papers["1"].abstract == "" and db.papers["3"].abstract == "Short summary."
    assert db.preprints == {"2"}
    assert db.matches == {"1": [1, 2], "2": [1], "3": [1, 2]}
    assert [q["selected"] for q in db.queries] == [["1", "2", "3"], []]
    assert all(q["skipped"] == 1 and q["fetched"] == 4 and not q["truncated"] for q in db.queries)


def test_limits_and_skipped_invalid_rows(run_pages):
    pages = [page(201, [med(n + 1) for n in range(i, i + 50)], str(i)) for i in range(0, 200, 50)]
    queries = ["unsupported:field", "alpha", "alpha"] + [f"term{n}" for n in range(7)]
    db, calls, events = run_pages(pages + [page(1, [None])] + [page(0, [])] * 5, queries)
    assert len(calls) == 10 and len(db.queries) == 7 and len(db.papers) == 200
    assert db.queries[0]["truncated"] and db.queries[0]["fetched"] == 200
    assert db.queries[1]["skipped"] == 1
    assert db.queries[2]["total"] == 0 and not db.queries[2]["truncated"]
    assert len(events) >= 7


def test_partial_page_failure_and_recovery(run_pages):
    db, calls, _ = run_pages([
        page(5, [med(91)], "next"),
        httpx.Response(503), httpx.Response(503),
        httpx.Response(429, headers={"Retry-After": "0"}), page(1, [med(92)]),
    ], ["alpha", "beta"])
    assert len(calls) == 5
    assert list(db.papers) == ["91", "92"]
    assert db.queries[0]["error"] and db.queries[0]["truncated"] and db.queries[0]["fetched"] == 1
    assert "error" not in db.queries[1]


def test_stuck_cursor_does_not_loop(run_pages):
    db, calls, _ = run_pages([page(5, [med(1)], "again"), page(5, [med(2)], "again")], ["alpha"])
    assert len(calls) == 2 and db.queries[0]["truncated"]


def test_expired_deadline_is_visible(run_pages):
    db, calls, _ = run_pages([], ["alpha"], remaining=-1)
    assert not calls and not db.papers
    assert db.queries[0]["error"] and db.queries[0]["truncated"]


def test_retry_cannot_exceed_deadline(run_pages):
    db, calls, _ = run_pages([httpx.Response(429, headers={"Retry-After": "4"})], ["alpha"], remaining=3)
    assert len(calls) == 1 and db.queries[0]["error"] == "TimeoutError"


def test_flat_metadata_flags_and_repeated_record(run_pages):
    db, _, _ = run_pages([
        page(3, [med(1, pubType="Preprint"), med(2, pubType="Retraction"),
                 med(3, pubTypeList={"pubType": "Retracted Publication"})]),
        page(1, [med(1, abstractText="Available on second query.")]),
    ], ["alpha", "beta"])
    assert list(db.papers) == ["1"] and db.preprints == {"1"}
    assert db.papers["1"].abstract == "Available on second query."
    assert db.matches == {"1": [1, 2]}
