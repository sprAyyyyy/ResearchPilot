"""Offline full-text tests. Fixtures are inert, invented records."""
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


@pytest.fixture
def oa(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import open_text

    clock = SimpleNamespace(now=10.0)
    clock.monotonic = lambda: clock.now
    clock.sleep = lambda seconds: setattr(clock, "now", clock.now + seconds)
    monkeypatch.setattr(open_text, "time", clock)
    return open_text


def paper(**fields):
    from live_review.literature import Record
    attrs = dict(pmid="243", pmcid="PMC456", doi="10.1000/test", title="Training",
                 journal="Study", year="2020", authors="A", abstract="Abstract", license="cc by")
    return Record(**{**attrs, **fields})


XML = b"""<!DOCTYPE article PUBLIC "-//EXAMPLE" "untrusted.dtd">
<article><front><article-meta><article-id pub-id-type="pmcaid">456</article-id>
<article-id pub-id-type="doi">10.1000/TEST</article-id>
<abstract><p>Do not copy abstract</p></abstract></article-meta></front>
<body><sec><title>Methods</title><sec><title>Study design</title><p>A <italic>randomized</italic> test.</p>
</sec></sec><sec><title>Results</title><p>Observed improvements.</p>
<table-wrap><label>Table 1</label><caption><p>Endurance</p></caption>
<table><thead><tr><th>Group</th><th>Time (min)</th></tr></thead>
<tbody><tr><th>Exercisers</th><td>27</td></tr></tbody></table></table-wrap>
<fig><label>Fig. 1</label><caption><p>Chart details</p></caption></fig>
<ref-list><ref><p>Skip this citation</p></ref></ref-list></sec></body>
<back><p>Ignore bibliography</p></back></article>"""


def execute(oa, responses, source=None, deadline=55):
    calls, logs = [], []

    def handle(req):
        calls.append(req.url)
        return responses.pop(0)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = oa.fetch_full(client, source or paper(), deadline, logs.append)
    return result, calls, logs


def test_xml_sections_caption_and_rows(oa):
    report, calls, _ = execute(oa, [httpx.Response(200, content=XML)])
    assert len(calls) == 1 and calls[0].host == "www.ebi.ac.uk" and calls[0].path.endswith("/PMC456/fullTextXML")
    assert report["pmcid"] == "PMC456" and report["via"] == "Europe PMC XML"
    assert report["license"] == "cc by"
    parts = report["parts"]
    assert any("Study design" in k and "A randomized test." in v for k, v in parts)
    assert any("Table 1" in k and "Time (min)" in v for k, v in parts)
    assert any("Table 1" in k and "Exercisers" in v and "27" in v for k, v in parts)
    assert any("Fig. 1" in k and "Chart details" in v for k, v in parts)
    assert not any(term in str(parts) for term in ("abstract", "Skip", "bibliography"))


def test_bioc_fallback_does_not_follow_redirects(oa):
    data = [{"documents": [{"id": "PMC456", "passages": [
        {"infons": {"section_type": "TITLE", "type": "front"}, "text": "Not body"},
        {"infons": {"section_type": "METHODS", "type": "title_1"}, "text": "Procedure"},
        {"infons": {"section_type": "METHODS", "type": "paragraph"}, "text": "A randomized test."},
        {"infons": {"section_type": "TABLE", "type": "table", "id": "t1"}, "text": "Name\tTime\nA\t7"},
        {"infons": {"section_type": "REF", "type": "ref"}, "text": "Skip this citation"},
    ]}]}]
    result, calls, _ = execute(oa, [
        httpx.Response(301, headers={"Location": "https://example.org/secret"}),
        httpx.Response(200, json=data)])
    assert [url.host for url in calls] == ["www.ebi.ac.uk", "www.ncbi.nlm.nih.gov"]
    assert result["via"] == "NCBI BioC"
    assert any(k == "Procedure" and "randomized" in v for k, v in result["parts"])
    assert any("7" in v for k, v in result["parts"])
    assert "Skip" not in str(result) and "Not body" not in str(result)


@pytest.mark.parametrize("field,value", [("license", "cc by-nc"), ("license", ""), ("pmcid", "PMC123?a")])
def test_requires_approved_license_and_id(oa, field, value):
    with pytest.raises(ValueError):
        execute(oa, [], paper(**{field: value}))


@pytest.mark.parametrize("payload", [
    XML.replace(b">456<", b">457<"),
    XML.replace(b"10.1000/TEST", b"10.1000/OTHER"),
    b'<!DOCTYPE article [<!ENTITY test "unsafe">]><article/>',
    b"<article/>",
])
def test_reject_bad_xml_and_wrong_bioc(oa, payload):
    with pytest.raises(ValueError) as exc:
        execute(oa, [httpx.Response(200, content=payload),
                     httpx.Response(200, json=[{"documents": [{"id": "PMC457", "passages": []}]}])])
    assert "http" not in str(exc.value).lower()


def test_retry_is_bounded_and_deadline_aware(oa):
    result, calls, _ = execute(oa, [httpx.Response(429, headers={"Retry-After": "2"}),
                                     httpx.Response(200, content=XML)])
    assert result["parts"] and len(calls) == 2 and oa.time.now >= 12
    with pytest.raises(ValueError):
        execute(oa, [], deadline=1)
    with pytest.raises(ValueError, match="429"):
        execute(oa, [httpx.Response(429, headers={"Retry-After": "180"}) for _ in range(2)])


def test_bound_response_and_suppress_untrusted_diagnostics(oa, monkeypatch):
    monkeypatch.setattr(oa, "_LIMIT", 16)
    with pytest.raises(ValueError, match="上限"):
        execute(oa, [httpx.Response(200, content=XML), httpx.Response(200, json=[])])

    def untrusted(*args):
        raise ValueError("https://example.org/untrusted")

    monkeypatch.setattr(oa, "_get", untrusted)
    with pytest.raises(ValueError) as failure:
        execute(oa, [])
    assert "example.org" not in str(failure.value)


def test_ambiguous_doi_does_not_assign_a_license(oa):
    records = [{"source": "MED", "pmcid": pid, "doi": "10.1000/test", "license": "cc by"}
               for pid in ("PMC323", "PMC999")]
    item = paper(provider="Crossref", pmid="", pmcid="", license="")
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"resultList": {"result": records}}))
    with httpx.Client(transport=transport) as client:
        oa.resolve_oa(client, [item], 40, print)
    assert not item.pmcid and not item.license


def test_crossref_exact_doi_only(oa):
    def entry(doi, pmcid):
        return {"source": "MED", "doi": doi, "pmcid": pmcid, "pmid": "88", "license": "cc by",
                "title": "Different source metadata"}
    records = [entry("10.1000/TEST", "PMC123"), entry("10.1000/other", "PMC321")]

    def query(req):
        assert req.url.host == "www.ebi.ac.uk" and req.url.path.endswith("/search")
        assert "10.1000/test" in req.url.params["query"]
        assert "pdf" not in req.url.params["query"].lower()
        return httpx.Response(200, json={"resultList": {"result": records}})

    r = paper(provider="Crossref", pmid="", pmcid="", license="")
    second = paper(provider="OpenAlex", doi="10.1000/different", pmid="", pmcid="", license="")
    pdf = paper(provider="PDF", doi="10.1000/pdf", pmid="", pmcid="", license="")
    with httpx.Client(transport=httpx.MockTransport(query)) as client:
        oa.resolve_oa(client, [r, second, pdf], time.monotonic()+20, print)
    assert (r.pmcid, r.license, r.pmid, r.title, r.uid) == (
        "PMC123", "cc by", "", "Training", "doi:10.1000/test")
    assert not second.pmcid and not pdf.pmcid
