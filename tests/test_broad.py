"""Boundary tests for the public, first-page academic catalog. No live calls."""
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


def cr(doi="10.4321/example", **kwargs):
    return {"title": ["Fictional <i>paper</i>"], "DOI": doi, "type": "journal-article",
            "author": [{"family": "Lee", "given": "Carol"}], "published": {"date-parts": [[2024]]}, **kwargs}


def cross(*items, count=None):
    return httpx.Response(200, json={"message": {"total-results": len(items) if count is None else count,
                                                "items": list(items)}})


def oa(ident="W42", **kwargs):
    return {"id": "https://openalex.org/"+ident, "title": "Fixture",
            "abstract_inverted_index": {"the": [0, 3], "second": [1], "and": [2], "last": [4]}, **kwargs}


def openalex(*items):
    return httpx.Response(200, json={"meta": {"count": len(items)}, "results": list(items)})


@pytest.fixture
def run(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import broad

    timer = SimpleNamespace(value=time.monotonic())

    def sleep(delta):
        timer.value += delta

    monkeypatch.setattr(broad, "time", SimpleNamespace(monotonic=lambda: timer.value, sleep=sleep))
    clients = []

    def make(*responses):
        seen = []
        queue = iter(responses)

        def handler(request):
            assert request.url.host in {"api.openalex.org", "api.crossref.org"}
            assert "api_key" not in request.url.params
            seen.append(request)
            return next(queue)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        clients.append(client)
        return broad.BroadCatalog(client, timer.value+40, lambda _: None), seen

    yield make
    for client in clients:
        client.close()


def test_crossref_jats_metadata_withdrawals_and_preprints(run):
    db, seen = run(cross(cr("10.4321/EXAMPLE", abstract="<jats:p>Alpha beta gamma.</jats:p>"),
                          cr("10.4321/pre", type="posted-content"),
                          cr("10.4321/retracted", **{"updated-by": [{"type": "retraction"}]}),
                          cr("http://malicious.invalid"), cr("10.4321/title-only"), count=120))
    db.collect_broad(["education outcomes"], ("Crossref",))
    assert seen[0].url.params["query.bibliographic"] == "education outcomes"
    assert seen[0].url.params["rows"] == "40"
    assert seen[0].url.params["filter"] == "has-abstract:true" and db.queries[0]["abstract_only"]
    p = db.papers["doi:10.4321/example"]
    assert (p.title, p.pmid, p.pmcid, p.year) == ("Fictional paper", "", "", "2024")
    assert p.abstract == "Alpha beta gamma." and p.author_names == ("Lee, Carol",)
    assert db.papers["doi:10.4321/title-only"].abstract == ""
    assert db.preprints == {"doi:10.4321/pre"}
    assert db.queries[0]["skipped"] == 2 and db.queries[0]["truncated"]


def test_matching_doi_enriches_without_mixing_source_text(run):
    db, _ = run(cross(cr()), openalex(oa(doi="https://doi.org/10.4321/Example"),
                                      oa("W43", is_retracted=True),
                                      oa("W44", abstract_inverted_index={"not": [0], "contiguous": [2]})))
    db.collect_broad(["some topic"])
    assert db.papers["W42"].abstract == "the second and the last"
    assert db.papers["W42"].provider == "OpenAlex"
    assert db.papers["W44"].abstract == ""
    assert db.matches == {"W42": [1, 2], "W44": [2]}
    assert db.queries[0]["selected"] == ["W42"] and db.queries[1]["selected"] == ["W44"]


def test_only_first_crossref_is_filtered_and_refresh_can_override(run):
    db, seen = run(cross(), cross(), cross())
    db.collect_broad(["first topic", "second topic"], ("Crossref",))
    db.collect_broad(["third topic"], ("Crossref",), abstract_only=True)
    assert [q["abstract_only"] for q in db.queries] == [True, False, True]
    assert [req.url.params.get("filter") for req in seen] == ["has-abstract:true", None, "has-abstract:true"]


def test_mixed_source_keeps_query_numbers_and_rejects_conflicting_id(run):
    db, _ = run(
        cross(cr(abstract="Example of a verified passage.")),
        openalex(oa(doi="10.4321/example"), oa(doi="10.4321/other")),
    )
    db._page = lambda *_: {"hitCount": 1, "resultList": {"result": [
        {"source": "MED", "pmid": "41", "doi": "10.4321/example", "title": "Med title"}
    ]}}
    db.collect(["example"])
    db.collect_broad(["broad sample"])
    assert db.matches == {"doi:10.4321/example": [1, 2, 3]}
    assert db.queries[-1]["skipped"] == 1


@pytest.mark.parametrize("code", [403, 429, 503])
def test_unavailable_source_does_not_block_other_or_repeat(run, code):
    db, seen = run(cross(cr()), httpx.Response(code), cross(cr("10.4321/second")))
    db.collect_broad(["some topic", "second topic"])
    assert [r.url.host for r in seen] == ["api.crossref.org", "api.openalex.org", "api.crossref.org"]
    assert str(code) in db.queries[1]["error"] and db.queries[1]["truncated"]
    assert len(db.papers) == 2


def test_checks_provider_limits_skips_unsafe_queries_and_retries_once(run):
    db, seen = run(httpx.Response(502), *[cross() for _ in range(7)])
    db.collect_broad(["", "unsafe:command", "http://example.com", "a"*201, "valid phrase", "valid phrase"]
                     + [f"Query {i}" for i in range(8)], ("Crossref",))
    assert len(seen) == 8 and len(db.queries) == 7
    assert db.queries[0]["query"] == "valid phrase"
    with pytest.raises(ValueError):
        run()[0].collect_broad(["first"], ("untrusted",))


def test_refetch_checks_identity_and_never_uses_provider_urls(run):
    db, seen = run(httpx.Response(200, json={"message": cr()}),
                   httpx.Response(200, json=oa("W21")), httpx.Response(200, json=oa("W22")))
    crossref = dict(provider="Crossref", uid="doi:10.4321/example", doi="10.4321/example", url="https://example.com/")
    alex = dict(provider="OpenAlex", uid="W21", openalex_id="W21", doi="")
    db.refetch([crossref, alex])
    assert [r.url.path for r in seen] == ["/works/10.4321/example", "/works/W21"]
    assert set(db.papers) == {"doi:10.4321/example", "W21"}
    with pytest.raises(ValueError):
        db.refetch([alex])
    for invalid in ["10.4321/../../admin", "10.4321/jump?token=", "10.4321/%2e%2E/"]:
        with pytest.raises(ValueError):
            db.refetch([{**crossref, "uid": "doi:"+invalid, "doi": invalid}])
    assert len(seen) == 3
