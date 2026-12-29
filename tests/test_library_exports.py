"""Offline serialization and download checks for a fictional screening ledger."""

import csv
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def server(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import server
    return server


@pytest.fixture
def report():
    return {
        "title": "文献综述", "question": "文献覆盖如何？", "summary": "证据不足",
        "sources": [], "sections": [], "generated_at": "2026-01-01", "elapsed": 12,
        "queries": [{"query": "example", "total": 78, "fetched": 52, "truncated": True},
                    {"query": "title search", "total": None, "error": "Timeout", "fetched": 0}],
        "coverage": "仅处理部分结果", "warnings": ["摘要不足 <script>"], "review_status": "partial",
        "library": [
            {"pmid": str(i), "pmcid": "PMC123", "doi": "10.1234/example", "year": "2000",
             "journal": "Example journal", "authors": "Example AA, Sample B.",
             "title": f"Title {i}", "reason": f"理由 {i}", "tier": tier,
             "access": "摘要", "queries": [1], "ref": None}
            for i, tier in enumerate(["direct", "related", "background", "exclude", "pending"], 1)
        ],
    }


def download(server, report, extension):
    result = {}
    item = {"status": "done", "report": report, "events": []}
    handler = SimpleNamespace(
        path=f"/download/{'a'*32}/report.{extension}",
        server=SimpleNamespace(snapshot=lambda _: item),
        _allowed=lambda **_: True,
        _error=lambda code, error: pytest.fail(f"{code} {error}"),
        _send=lambda code, body, kind, download: result.update(
            code=code, body=body, kind=kind, download=download),
    )
    server.Handler.do_GET(handler)
    assert result["code"] == 200 and result["kind"] == extension and result["download"] is True
    assert server._TYPES[extension]
    return result["body"]


def test_csv_retains_all_decisions_and_prevents_formula_execution(server, report):
    report["library"][0].update(
        title="\t=1+2", authors=" +CMD", reason="\ufeff@invalid", journal="\n-123",
    )
    data = download(server, report, "csv")
    assert data.startswith("\ufeff")
    rows = list(csv.DictReader(io.StringIO(data[1:])))
    assert [r["PMID"] for r in rows] == list("12345")
    assert rows[-1]["筛选分类"] == "待复核"
    assert rows[-1]["命中检索式"] == "example"
    assert rows[-1]["PubMed"] == "https://pubmed.ncbi.nlm.nih.gov/5/"
    assert all(rows[0][key].startswith("'") for key in ["题名", "作者", "筛选理由", "期刊"])


def test_ris_includes_only_selected_records_and_flattens_newlines(server, report):
    report["library"][0]["title"] = "First\r\nER  -\nTY  - BOOK"
    report["library"][0]["author_names"] = ["Van der Example, Jan", "Sample, Ola"]
    data = download(server, report, "ris")
    assert [line for line in data.splitlines() if line.startswith("TY  -")] == ["TY  - JOUR"] * 3
    assert data.splitlines().count("ER  -") == 3
    assert "TI  - Title 2" in data and "TI  - Title 3" in data
    assert "Title 4" not in data and "Title 5" not in data
    assert "AU  - Example, AA" in data and "AU  - Sample, B" in data
    assert "AU  - Van der Example, Jan\r\nAU  - Sample, Ola" in data
    assert "DO  - 10.1234/example" in data and "UR  - https://pubmed.ncbi.nlm.nih.gov/1/" in data


@pytest.mark.parametrize("kind", ["md", "html"])
def test_review_reports_screening_even_without_citations(server, report, kind):
    report["library"][0].update(reason="危险 <script> | 单元格", pmid="9/javascript:foo")
    data = download(server, report, kind)
    assert all(x in data for x in ["文献综述", "仅处理部分结果", "待复核", "截断", "78", "52", "Timeout"])
    assert "摘要不足 &lt;script&gt;" in data and "危险 &lt;script&gt;" in data
    assert "理由 3" in data and "Title 2" in data and "CSV" in data
    assert "https://pubmed.ncbi.nlm.nih.gov/9/" not in data
    assert "https://pubmed.ncbi.nlm.nih.gov/2/" in data
    assert "javascript:foo)" not in data
    assert "<script>" not in data


def test_empty_and_legacy_exports(server, report):
    report.update(library=[], review_status="insufficient")
    assert download(server, report, "ris") == ""
    assert len(download(server, report, "csv").splitlines()) == 1
    assert "证据不足" in download(server, report, "html")
    for key in ["library", "coverage", "warnings", "review_status"]:
        del report[key]
    report["queries"] = [{"query": "legacy", "total": 1}]
    assert "命中 1 条" in download(server, report, "html")
    assert "命中 1 条" in download(server, report, "md")
    assert json.loads(download(server, report, "json")) == {**report, "events": []}


def test_large_library_and_citation_numbers(server, report):
    report["library"] = [
        dict(report["library"][0], title=f"Source {i}", pmid=str(i), ref=i if i <= 12 else None)
        for i in range(1, 1401)
    ]
    report["sources"] = [dict(row, n=row["ref"]) for row in report["library"][:12]]
    report["sections"] = [{"heading": "引用", "points": [{"text": "示例", "refs": [12]}]}]
    data = download(server, report, "html")
    assert 'href="#ref-12"' in data and 'id="ref-12"' in data
    assert "直接证据 [12]" in data and "Source 1400" in data
    assert len(list(csv.DictReader(io.StringIO(download(server, report, "csv"))))) == 1400
    assert download(server, report, "ris").splitlines().count("ER  -") == 1400
