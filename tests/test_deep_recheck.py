"""Recheck deep-review citations against original bytes and pinned publication services."""
import hashlib
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def review(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import check_export, open_text

    def unexpected(req):
        pytest.fail(f"Unexpected network request to {req.url.host}")

    client = httpx.Client
    monkeypatch.setattr(check_export.httpx, "Client",
                        lambda **kw: client(transport=httpx.MockTransport(unexpected), **kw))
    monkeypatch.setattr(open_text.time, "sleep", lambda _: None)
    return check_export, client


def report(source, via):
    return dict(title="Example", summary="Summary [1]",
                documents=[dict(uid=source["uid"], via=via, pmcid=source["pmcid"],
                                sha256=source["document_sha256"])],
                sources=[dict(source, n=1, kind="Context", comment="One test")],
                sections=[dict(heading="Section", points=[dict(text="Example", refs=[1])])])


@pytest.fixture
def uploaded(review, tmp_path):
    from live_review import deep
    from tests.test_pdf_extract import pdf

    raw = pdf(b"First page", b"", b"Results showed an increase in accuracy.", title="Sample title")
    path = tmp_path / "paper.pdf"
    path.write_bytes(raw)
    doc = dict(sha256=hashlib.sha256(raw).hexdigest(), title="Sample title",
               pages=["First page", "", "Results showed an increase in accuracy."])
    p, parts = deep.pdf_record(doc)
    p.evidence = dict(parts)
    p.title, p.pmid, p.doi = "Reconciled title", "1234", "10.1000/test"
    source = p.reference("an increase in accuracy.", "p. 3")
    return report(source, "PDF"), path


def test_pdf_recheck_real_worker_and_metadata_scope(review, uploaded):
    check, _ = review
    data, path = uploaded
    result = check.recheck(data, [path])[0]
    assert result["locator"] == "p. 3"
    assert {"document_sha256", "used_text_sha256", "quote", "offset_in_used_text", "locator"} <= set(result["matched"])
    assert not {"title", "doi", "pmid"} & set(result["matched"])
    assert not result.get("pmid") and not result.get("doi")


def test_matching_pdf_required_before_network(review, uploaded):
    check, _ = review
    data, path = uploaded
    with pytest.raises(ValueError, match="--pdf"):
        check.recheck(data)
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="--pdf"):
        check.recheck(data, [path])


@pytest.mark.parametrize("field,value", [("locator", "p. 1"), ("used_text_sha256", "0"*64),
                                          ("offset_in_used_text", 300), ("document_sha256", "1"*64)])
def test_invalid_pdf_citation_fails(review, uploaded, field, value):
    check, _ = review
    data, path = uploaded
    data["sources"][0][field] = value
    with pytest.raises(ValueError):
        check.recheck(data, [path])


def test_refetch_original_bioc_section_and_verify_digest(review, monkeypatch):
    from live_review import deep, literature

    check, client = review
    item = dict(pmid="30", pmcid="PMC456", title="Demo", license="cc by", source="MED")
    passage = "Measurements reflect physical activity."
    parts = deep.open_parts({"parts": [("Results", passage)]})
    p = literature.record(item, require_abstract=False)
    p.evidence = dict(parts)
    p.document_sha256 = deep.digest(parts)
    source = p.reference(passage, parts[0][0])
    data = report(source, "NCBI BioC")

    def response(req):
        if req.url.path.endswith("/search"):
            return httpx.Response(200, json={"resultList": {"result": [item]}})
        assert req.url.host == "www.ncbi.nlm.nih.gov" and "/PMC456/" in req.url.path
        return httpx.Response(200, json=[{"documents": [{"id": "PMC456", "passages": [
            {"infons": {"section_type": "RESULTS", "type": "paragraph"}, "text": passage}]}]}])

    monkeypatch.setattr(check.httpx, "Client",
                        lambda **kw: client(transport=httpx.MockTransport(response), **kw))
    audit = check.recheck(data)[0]
    assert audit["locator"] == "Results · ¶1" and audit["via"] == "NCBI BioC"
    passage = "Changed extra words. Measurements reflect physical activity."
    with pytest.raises(ValueError):
        check.recheck(data)
