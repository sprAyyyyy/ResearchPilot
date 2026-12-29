"""Offline checks for full-text coverage, local PDF identities and evidence links."""
import csv
import io
import re
from pathlib import Path

import pytest


@pytest.fixture
def exports(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import exports
    return exports


@pytest.fixture
def study():
    upload = dict(title="Paper <script>", provider="PDF", uid="pdf:"+"f"*64, tier="direct",
                  access="上传 PDF", reason="纳入", ref=1, queries=[])
    online = dict(title="Journal article", provider="Crossref", doi="10.1234/abc",
                  uid="doi:10.1234/abc", tier="related", access="部分正文", reason="纳入", ref=2, queries=[1])
    sources = [
        dict(upload, n=1, kind="Method", location="上传 PDF", locator="p. 2",
             quote="Example PDF text", document_sha256="f"*64, url="https://bad.invalid"),
        dict(online, n=2, kind="Finding", location="开放全文", locator="Results · ¶5", pmcid="PMC99",
             quote="Example open text", document_sha256="a"*64, url="https://pmc.ncbi.nlm.nih.gov/articles/PMC99/"),
    ]
    documents = [
        dict(uid=upload["uid"], title=upload["title"], kind="pdf", via="PDF", status="read",
             characters=1254, reviewed_chars=1254, sections=["p. 1", "p. 2"], page_count=2, sha256="f"*64),
        dict(uid=online["uid"], title=online["title"], kind="open", via="Europe PMC XML", status="partial",
             characters=2500, reviewed_chars=641, sections=["Results", "附录"], sha256="a"*64, reason="处理限制"),
        dict(title="Unavailable", kind="open", via="NCBI BioC", status="failed", reason="未取得 HTTP 429"),
        dict(title="Other work", kind="pdf", via="PDF", status="excluded", page_count=4,
             reason="本次未提取到与研究问题相关的正文证据"),
    ]
    english = dict(title="Review", question="Question", summary="Summary [1]", sources=sources,
                   sections=[dict(heading="Evidence", points=[dict(text="Example", refs=[1, 2])])])
    return dict(**english, english=english, review_status="partial", generated_at="2026", elapsed=5,
                library=[upload, online], documents=documents, deep_review=True, queries=[dict(query="practice")])


@pytest.mark.parametrize("renderer", ["html", "markdown", "english_html", "english_markdown"])
def test_coverage_and_locators(exports, study, renderer):
    result = getattr(exports, renderer)(study)
    for expected in ("p. 2", "Results · ¶5", "Europe PMC XML", "NCBI BioC", "641", "2500", "HTTP 429",
                     "https://pmc.ncbi.nlm.nih.gov/articles/PMC99/", "SHA-256", "f"*12, "#doc-1", "#doc-2"):
        assert expected in result
    for forbidden in ("<script>", "bad.invalid", "pubmed.ncbi.nlm.nih.gov", "file://"):
        assert forbidden not in result
    if renderer.startswith("english_"):
        assert not re.search(r"[\u3400-\u9fff]", result)
        assert "Uploaded PDF" in result and "Full-text coverage" in result and "images" in result
        assert "Full text not used" in result and "No relevant evidence" in result
        assert "Excluded from review" not in result
        assert "Direct evidence [1]" in result.replace("\\", "")
    else:
        assert "上传 PDF" in result and "全文阅读范围" in result and "图像" in result
        assert "直接证据 [1]" in result.replace("\\", "")


def test_no_fake_pdf_links(exports, study):
    rows = list(csv.DictReader(io.StringIO(exports.library_csv(study).lstrip("\ufeff"))))
    assert rows[0]["记录标识"] == study["library"][0]["uid"]
    assert rows[0]["文献链接"] == rows[0]["PubMed"] == ""
    assert "UR  -" not in exports.ris(study).split("ER  -")[0]
    study["sources"][1]["url"] = "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/"
    assert "PMC123" not in exports.html(study)


def test_no_claim_without_full_text(exports, study):
    study["documents"] = []
    assert "No full text" in exports.english_markdown(study)
    study.pop("deep_review")
    assert "Full-text coverage" not in exports.english_markdown(study)
