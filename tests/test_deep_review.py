"""Controlled tests for page provenance, isolation and map-stage failures."""

import base64
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def deep(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import deep
    return deep


def test_upload_limits_and_consent(deep):
    pdf = base64.b64encode(b"%PDF-1.7\n").decode()
    assert deep.uploads({}) == ()
    for data in ({"pdfs": [pdf]}, {"deep": True, "pdfs": [pdf], "pdf_consent": 1},
                 {"deep": True, "pdfs": ["abcd"], "pdf_consent": True},
                 {"deep": True, "pdfs": [pdf]*4, "pdf_consent": True}, {"deep": "no"}):
        with pytest.raises(ValueError):
            deep.uploads(data)
    assert deep.uploads({"deep": True, "pdfs": [pdf], "pdf_consent": True}) == (b"%PDF-1.7\n",)


def test_page_bound_anchor_and_immutable_source(deep):
    from live_review.engine import resolve
    txt = "A concrete sentence about the trial result."
    sha = hashlib.sha256(b"pdf").hexdigest()
    doc = dict(title="Paper", pages=["", txt], sha256=sha)
    p, parts = deep.pdf_record(doc)
    assert not p.pmid and p.uid == "pdf:"+sha
    p.evidence = dict(parts)
    p.fragments = parts
    draft = dict(title="Test", summary="Result [1]", sources=[dict(id=1, anchor=1, kind="Study", comment="Comment")],
                 sections=[dict(heading="Results", points=[dict(text="Observation", refs=[1])])])
    ref = resolve(draft, [p])["sources"][0]
    assert ref["locator"] == "p. 2" and ref["location"] == "上传 PDF"
    assert ref["quote"] == txt and ref["document_sha256"] == sha and ref["url"] == ""
    with pytest.raises(ValueError):
        p.reference(txt, "p. 1")


def test_reader_requires_delivered_evidence(deep):
    p, parts = deep.pdf_record(dict(title="Study", pages=["This is actual page text."], sha256="a"*64))
    row = deep.document(p, "pdf", "PDF")
    db = SimpleNamespace(log=lambda m: None)
    deep.read_documents([(p, row, parts)], db, "Question?", lambda task, data: {"read": []})
    assert not row["reviewed_chars"] and not p.fragments and row["status"] == "failed"
