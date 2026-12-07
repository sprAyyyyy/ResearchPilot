from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from time import monotonic

import pytest

from researchpilot.academic_evidence import AcademicLocalPDF
from researchpilot.documents import LocalPDFBinding
from researchpilot.embeddings import FakeEmbedding
from researchpilot.full_text import FullTextAccess, PDFError
from researchpilot.retrieval import ChromaEvidenceStore
from researchpilot.schemas import Paper
from tests.test_day07k import pdf_bytes


def _fixture(tmp_path):
    paper = Paper(
        "openalex:W123", "Fictional academic source", ("Fictional Author",), 2024,
        doi="10.1234/fictional", openalex_id="https://openalex.org/W123", source="openalex", provider="openalex",
        access_level="abstract", abstract="An original fictional abstract.",
    )
    filename = "fixture.pdf"
    data = pdf_bytes(("Fictional experiment method.",))
    (tmp_path / filename).write_bytes(data)
    access = FullTextAccess("authorized_local", usage="permitted", redistribution="permitted", license="CC0-1.0")
    binding = LocalPDFBinding(paper.paper_id, "academic", paper.title, paper.doi, "main", filename,
                              "fixture", sha256(data).hexdigest(), access)
    return paper, AcademicLocalPDF(tmp_path, filename, binding, "fixture permission", cloud_excerpt_approved=True)


@pytest.mark.parametrize("invalid", ["title", "doi", "hash", "identity", "local", "cloud", "redistribution", "license"])
def test_academic_binding_rejects_unverified_bytes_and_rights(tmp_path, invalid):
    pytest.importorskip("chromadb")
    paper, fixture = _fixture(tmp_path)
    binding = fixture.binding
    binding = {
        "title": lambda: replace(binding, title="Wrong title"),
        "doi": lambda: replace(binding, doi="10.1234/wrong"),
        "hash": lambda: replace(binding, expected_pdf_sha256="b" * 64),
        "identity": lambda: replace(binding, paper_id="openalex:W999"),
        "local": lambda: replace(binding, access=replace(binding.access, usage="unknown")),
        "redistribution": lambda: replace(binding, access=replace(binding.access, redistribution="unknown")),
        "license": lambda: replace(binding, access=replace(binding.access, license=None)),
    }.get(invalid, lambda: binding)()
    fixture = replace(fixture, binding=binding, cloud_excerpt_approved=invalid != "cloud")
    with closing(ChromaEvidenceStore(tmp_path / "store", FakeEmbedding(), "academic", full_text=True)) as store:
        store.ingest(paper)
        with pytest.raises((ValueError, PDFError)):
            fixture.import_into(store, monotonic() + 10)
        assert all(not e.pdf for e in store.retrieve_evidence("experiment", (paper.paper_id,), 10).evidence)


@pytest.mark.parametrize("event", ["revision", "retraction"])
def test_academic_pdf_evidence_is_invalidated(tmp_path, event):
    pytest.importorskip("chromadb")
    if not all(Path(path).is_file() for path in ("/usr/bin/pdfinfo", "/usr/bin/pdftotext", "/usr/bin/prlimit")):
        pytest.skip("requires local Poppler")
    paper, fixture = _fixture(tmp_path)
    with closing(ChromaEvidenceStore(tmp_path / "store", FakeEmbedding(), "academic", full_text=True)) as store:
        store.ingest(paper)
        fixture.import_into(store, monotonic() + 10)
        records = store.retrieve_evidence("experiment", (paper.paper_id,), 10).evidence
        assert any(e.pdf for e in records) and all(store.validate_evidence(e) for e in records)
        store.ingest(replace(paper, abstract="Revised fictional abstract.") if event == "revision"
                     else replace(paper, is_retracted=True))
        assert not any(store.validate_evidence(e) for e in records)
        assert not any(e.pdf for e in store.retrieve_evidence("experiment", (paper.paper_id,), 10).evidence)
