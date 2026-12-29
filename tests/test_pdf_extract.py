"""Exercise the actual local subprocess using small in-memory PDF documents."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


@pytest.fixture
def extract(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import pdf_extract
    return pdf_extract


def pdf(*pages, title="Untitled", encrypted=False):
    writer = PdfWriter()
    writer.add_metadata({"/Title": title})
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    for content in pages:
        page = writer.add_blank_page(width=600, height=800)
        if not content:
            continue
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        body = b" ".join(b"(" + line + b") Tj 0 -20 Td" for line in content.split(b"\n"))
        stream.set_data(b"BT /F1 12 Tf 30 750 Td " + body + b" ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("test-document")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_physical_page_order_and_metadata(extract):
    data = pdf(b"Article heading\nA   B    C", b"", b"Final results 123", title="研究的原题")
    result = extract.parse_pdf(data)
    assert result == {"sha256": hashlib.sha256(data).hexdigest(), "title": "研究的原题",
                      "pages": ["Article heading\nA   B    C", "", "Final results 123"]}


def test_first_page_fallback_and_page_boundary(extract):
    result = extract.parse_pdf(pdf(b"Actual first line\nSecond line", *([b""] * 79)))
    assert result["title"] == "Actual first line"
    assert len(result["pages"]) == 80 and result["pages"][-1] == ""


@pytest.mark.parametrize("data, hint", [
    (b"untrusted syntax", "PDF"),
    (b"%PDF-1.4\nuntrusted syntax\n%%EOF", "PDF"),
    (pdf(b""), "文字"),
    (pdf(b"Untrusted contents", encrypted=True), "加密"),
    (pdf(*([b""] * 81)), "80"),
    (pdf(b"A" * 500001), "50"),
], ids=["type", "broken", "no-text", "encrypted", "pages", "characters"])
def test_invalid_documents_are_not_returned(extract, data, hint, capfd):
    with pytest.raises(ValueError, match=hint):
        extract.parse_pdf(data)
    assert capfd.readouterr() == ("", "")


def test_size_check_precedes_process_start(extract, monkeypatch):
    monkeypatch.setattr(extract.subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected launch"))
    with pytest.raises(ValueError, match="12"):
        extract.parse_pdf(b"%PDF-1.4" + bytes(12 * 1024 * 1024))


def test_process_timeout(extract, monkeypatch):
    monkeypatch.setattr(extract, "_TIMEOUT", 0)
    with pytest.raises(ValueError, match="超时"):
        extract.parse_pdf(pdf(b"Limited document"))


def test_pdf_worker_resource_limits(extract, monkeypatch):
    if os.name != "nt":
        # Observe both limits inside a real extractor, without changing the pytest process.
        probe = """
import json, resource, runpy, sys
worker = runpy.run_path(sys.argv[1])
result = worker["_extract"]()
print(json.dumps([result["pages"], resource.getrlimit(resource.RLIMIT_AS)]))
"""
        child = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", probe, extract.__file__],
            input=pdf(b"Limited document"), capture_output=True, check=True, timeout=25,
        )
        assert json.loads(child.stdout) == [["Limited document"], [512 * 1024 * 1024] * 2]
        return

    # The Windows host must reject the upload if the Job Object cannot be attached.
    def unavailable(_process):
        raise OSError("private kernel detail")

    monkeypatch.setattr(extract, "_windows_job", unavailable)
    with pytest.raises(ValueError, match="PDF") as exc:
        extract.parse_pdf(pdf(b"Untrusted contents"))
    assert "private" not in str(exc.value)
