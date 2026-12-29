"""Local boundary tests, not evidence of scientific quality."""
from pathlib import Path

import pytest


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import engine
    return engine


def paper(n=1):
    from live_review.literature import record
    return record({"pmid": str(n), "source": "MED", "title": f"Test record {n}",
                   "abstractText": "This is synthetic offline testing text. " * 3})


def test_missing_abstract_retained_only_as_metadata(engine):
    from live_review.literature import record
    raw = {"pmid": "701", "source": "MED", "title": "No abstract"}
    assert record(raw) is None
    assert record(raw, require_abstract=False).abstract == ""


def test_uncertain_records_are_not_silently_excluded(engine):
    result = engine.decisions({"include": [[1, "direct", "纳入测试"], [3, "background", "冲突"]],
                               "offtopic": [2, 3, 9]}, 4)
    assert [v[0] for v in result] == ["direct", "exclude", "pending", "pending"]


def test_anchor_resolves_to_original_and_citation_numbers_are_remapped(engine):
    papers = [paper(n) for n in range(1, 11)]
    answer = {"title": "本地验证", "summary": "合成资料[10]。",
              "sources": [{"id": 10, "anchor": 1, "kind": "测试", "comment": "离线结构测试"}],
              "sections": [{"heading": "比较", "points": [{"text": "结构测试", "refs": [10]}]}]}
    report = engine.resolve(answer, papers)
    assert report["sources"][0]["quote"] in papers[9].abstract
    assert report["sources"][0]["pmid"] == "10"
    assert report["summary"] == "合成资料[1]。"
    assert report["sections"][0]["points"][0]["refs"] == [1]
    for bad in [0, False, 5000]:
        answer["sources"][0]["anchor"] = bad
        with pytest.raises(ValueError):
            engine.resolve(answer, papers)


def test_invalid_summary_citations(engine):
    with pytest.raises(ValueError):
        engine.remap_summary("证据[1][9]", {1: 1})


@pytest.mark.parametrize("failure", ["screen", "write", "empty"])
def test_library_survives_incomplete_synthesis(engine, monkeypatch, failure):
    def collect(db, queries):
        db.queries.append(dict(query=queries[0], total=0 if failure == "empty" else 1,
                               truncated=False, fetched=0 if failure == "empty" else 1))
        if failure != "empty":
            db.papers["1"] = paper()
            db.matches["1"] = [1]

    def broken_model(task, data, deadline, **kwargs):
        if task == engine.SCREEN and failure == "write":
            return {"include": [[1, "direct", "test text"]]}
        raise RuntimeError("deliberate offline failure")

    monkeypatch.setattr(engine.Catalog, "collect", collect)
    monkeypatch.setattr(engine, "model", broken_model)
    report = engine.investigate("test", lambda line: None, saved={"queries": ["test"]})
    assert not report["sources"] and report["review_status"] == "insufficient"
    if failure == "empty":
        assert not report["library"]
    else:
        row, = report["library"]
        assert row["tier"] == ("pending" if failure == "screen" else "direct")
        assert row["ref"] is None
