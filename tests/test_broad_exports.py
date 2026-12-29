"""Fictional records exercising multi-discipline downloads without remote access."""

import csv
import io
from pathlib import Path

import pytest


@pytest.fixture
def exports(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import exports
    return exports


@pytest.fixture
def review():
    base = dict(title="Example", year="2005", tier="direct", authors="Test AA, Example B.",
                journal="Journal", pmid="", pmcid="", access="摘要", reason="示例", url="https://bad.invalid/path")
    first = dict(base, uid="doi:10.1234/example(1)", provider="Crossref",
                 doi="10.1234/example(1)", ref=1, queries=[1], openalex_id="")
    second = dict(base, uid="W999", provider="OpenAlex", openalex_id="W999", doi="", ref=2, queries=[2])
    return dict(title="综述", question="提问", summary="示例", generated_at="2026-01-01", elapsed=10,
                discipline_label="教育学", focus="词汇记忆 <script>", index="多学科索引",
                queries=[dict(provider="Crossref", query="first", total=2, fetched=2),
                         dict(provider="OpenAlex", query="second", total=3, fetched=3)],
                library=[first, second], sources=[dict(x, n=x["ref"]) for x in (first, second)],
                sections=[dict(heading="比较", points=[dict(text="示例", refs=[1, 2])])])


@pytest.mark.parametrize("renderer", ["html", "markdown"])
def test_links_and_search_provenance(exports, review, renderer):
    result = getattr(exports, renderer)(review)
    for phrase in ("教育学", "词汇记忆 &lt;script&gt;", "多学科索引", "Crossref · 命中 2", "OpenAlex · 命中 3"):
        assert phrase in result
    assert result.count("https://doi.org/10.1234/example%281%29") == 2
    assert result.count("https://openalex.org/W999") == 2
    for forbidden in ("<script>", "https://bad.invalid", "pubmed.ncbi"):
        assert forbidden not in result


def test_non_medical_csv_and_ris(exports, review):
    rows = list(csv.DictReader(io.StringIO(exports.library_csv(review).lstrip("\ufeff"))))
    assert [(r["PMID"], r["数据源"], r["OpenAlex ID"], r["文献链接"]) for r in rows] == [
        ("", "Crossref", "", "https://doi.org/10.1234/example%281%29"),
        ("", "OpenAlex", "W999", "https://openalex.org/W999"),
    ]
    records = exports.ris(review).split("ER  -")
    assert "DB  - Crossref" in records[0] and "UR  - https://doi.org/10.1234/example%281%29" in records[0]
    assert "DB  - OpenAlex" in records[1] and "AN  - W999" in records[1]
    assert "UR  - https://openalex.org/W999" in records[1]
    assert not any("PubMed" in text for text in records)


def test_distinct_records_with_blank_pmids_do_not_share_a_citation(exports, review):
    review["library"][1]["ref"] = 1
    result = exports.html(review)
    assert result.count("直接证据 [1]") == 1
    assert "直接证据 · 未引用" in result


def test_reject_invalid_links_and_escape_metadata(exports, review):
    for collection in ("sources", "library"):
        review[collection][0].update(doi="10.1234/../../oops", uid="=formula", title="=formula")
        review[collection][1].update(openalex_id="W9/javascript:evil", uid="W9/javascript:evil")
    for renderer in (exports.markdown, exports.html, exports.ris, exports.library_csv):
        result = renderer(review)
        assert "https://bad.invalid" not in result
        assert "https://openalex.org/" not in result and "https://doi.org/" not in result
    first = next(csv.DictReader(io.StringIO(exports.library_csv(review).lstrip("\ufeff"))))
    assert first["题名"] == "'=formula"


def test_missing_provider_does_not_invent_crossref(exports, review):
    row = review["library"][0]
    row.pop("provider")
    assert "DB  - Crossref" not in exports.ris(review)


def test_book_and_conference_metadata(exports, review):
    review["library"][0]["work_type"] = "book-chapter"
    review["library"][1]["work_type"] = "proceedings-article"
    records = exports.ris(review)
    assert "TY  - CPAPER" in records and "TY  - CHAP" in records
    assert "T2  - Journal" in records and "JF  -" not in records


def test_legacy_and_current_medical_records(exports, review):
    row = dict(review["library"][0], provider="Europe PMC", pmid="55", pmcid="PMC456",
               openalex_id="", uid="55", ref=3)
    review["library"].append(row)
    review["sources"].append(dict(row, n=3, url="https://pmc.ncbi.nlm.nih.gov/articles/PMC456/"))
    data = exports.html(review)
    assert "https://pmc.ncbi.nlm.nih.gov/articles/PMC456/" in data
    assert "https://pubmed.ncbi.nlm.nih.gov/55/" in data
    assert "DB  - Europe PMC" in exports.ris(review)
    review["sources"][-1]["url"] = "https://pubmed.ncbi.nlm.nih.gov/99/"
    assert "https://pubmed.ncbi.nlm.nih.gov/99/" not in exports.markdown(review)
