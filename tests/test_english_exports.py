"""English offline exports use synthetic records, never a live research run."""

import re
from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def exports(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import exports
    return exports


@pytest.fixture
def report():
    records = [
        dict(title="Example paper", provider="Crossref", doi="10.1234/test(1)", ref=1,
             tier="direct", access="摘要", reason="中文理由"),
        dict(title="Another paper", provider="Europe PMC", pmid="77", pmcid="PMC88", ref=2,
             tier="related", access="摘要和正文片段", reason="中文理由"),
        dict(title="Additional paper", provider="OpenAlex", openalex_id="W99",
             tier="background", access="仅摘要，未获取匹配正文", reason="中文理由"),
        dict(title="Pending paper", tier="pending", access="仅题录", reason="中文理由"),
    ]
    sources = [
        dict(records[0], n=1, kind="直接证据", location="摘要", quote="Original text <sample>.", comment="解读"),
        dict(records[1], n=2, kind="相关证据", location="开放正文片段", quote="Full passage.", comment="解读",
             url="https://pmc.ncbi.nlm.nih.gov/articles/PMC88/"),
    ]
    english = dict(title="A review <script>", question="What was measured?", summary="Overview [1].",
                   sections=[dict(heading="Evidence", points=[dict(text="Discussion", refs=[1, 2]),
                                                             dict(text="Open question", refs=[])])],
                   sources=[dict(s, kind="Review", comment="Comment <script>") for s in sources],
                   focus="Classroom practice", discipline_label="Education", index="Multiple indexes",
                   coverage="Partial coverage", warnings=["Limited data <script>"])
    return dict(title="综述", question="提问", summary="摘要", generated_at="2026-01-01", elapsed=24,
                discipline_label="教育学", focus="教学", index="来源", coverage="覆盖范围", warnings=["限制"],
                library=records, sources=sources, review_status="partial", english=english,
                sections=[dict(heading="证据", points=[dict(text="讨论", refs=[1, 2]), dict(text="问题", refs=[])])],
                queries=[dict(provider="Crossref", query="test search", total=18, fetched=3, selected=[1],
                              abstract_only=True, truncated=True, skipped=2),
                         dict(provider="OpenAlex", query="another search", error="匿名访问暂不可用 HTTP 429"),
                         dict(provider="Europe PMC", query="last search", error="其他错误")])


@pytest.mark.parametrize("format", ["html", "markdown"])
def test_english_export_is_independent_and_preserves_sources(exports, report, format):
    original = deepcopy(report)
    result = getattr(exports, "english_" + format)(report)
    assert report == original
    assert not re.search(r"[\u4e00-\u9fff]", result)
    for text in ("A review &lt;script&gt;", "What was measured?", "Overview", "Discussion", "Classroom practice",
                 "Education", "Multiple indexes", "Partial coverage", "Limited data &lt;script&gt;",
                 "Original text &lt;sample&gt;.", "Full passage.", "Comment &lt;script&gt;",
                 "Review · Abstract", "Review · Open full-text excerpt", "Additional paper",
                 "https://openalex.org/W99", "https://pmc.ncbi.nlm.nih.gov/articles/PMC88/",
                 "https://pubmed.ncbi.nlm.nih.gov/77/", "Source unavailable", "HTTP 429",
                 "test search", "Hits 18", "Retrieved 3", "Records with abstracts only", "Results truncated",
                 "New after deduplication 1", "Skipped 2", "Category and citation", "Not cited",
                 "Abstract only, no matching full-text excerpt retrieved", "2026-01-01", 'id="ref-2"', "#ref-2"):
        assert text in result
    assert result.count("Source unavailable") == 2
    assert result.count("https://doi.org/10.1234/test%281%29") == 2
    assert "<script>" not in result and "Pending paper" not in result
    if format == "html":
        assert '<html lang="en">' in result and 'class="library"' in result
    chinese = getattr(exports, format)(report)
    assert "中文理由" in chinese and "A review" not in chinese


@pytest.mark.parametrize("format", ["english_html", "english_markdown"])
def test_no_english_or_inconsistent_citations_never_fall_back(exports, report, format):
    render = getattr(exports, format)
    en = report.pop("english")
    with pytest.raises(ValueError):
        render(report)
    report["english"] = en
    en["sections"][0]["points"][0]["refs"] = [3]
    with pytest.raises(ValueError):
        render(report)


@pytest.mark.parametrize("format", ["english_html", "english_markdown"])
def test_english_empty_library_and_untranslated_quotes(exports, report, format):
    render = getattr(exports, format)
    for variant in (report, report["english"]):
        variant["sources"][0]["quote"] = "摘录原文"
    assert "摘录原文" in render(report)
    for variant in (report, report["english"]):
        variant.update(sources=[], sections=[])
    report.update(library=[], review_status="insufficient")
    result = render(report)
    assert "Insufficient evidence" in result
    assert not re.search(r"[\u4e00-\u9fff]", result)
