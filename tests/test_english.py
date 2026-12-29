"""Offline invariants for the English edition. Live runs are checked separately."""
import copy
from pathlib import Path

import pytest


@pytest.fixture
def english(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import english
    return english


@pytest.mark.parametrize(("source", "text"), [
    ("正确率为 78.1% [1]", "Accuracy was 78.2% [1]."),
    ("正确率为 78.1% [1]", "Accuracy was 78.1 [1]."),
    ("文献[1][2]", "Studies [2][1]"),
    ("文献[1]", "Studies [1][2]"),
    ("数据", "Results https://example.org"),
    ("结论", "结论"),
    ("结论", None),
])
def test_translation_rejects_invalid_or_changed_fields(english, source, text):
    assert not english._matches(source, text)


def sample():
    return dict(title="综述", question="什么问题？", summary="摘要 [1]",
                sections=[dict(heading="结果", points=[dict(text="提高2%", refs=[1])])],
                sources=[dict(n=1, uid="record", title="Original article", kind="研究", comment="有限",
                              quote="The quoted passage.", location="摘要")],
                warnings=["警告"], focus="教育", discipline_label="教育学", coverage="纳入1篇")


def test_bad_field_retried_without_adding_references(english, monkeypatch):
    report = sample()
    before = copy.deepcopy(report)
    calls = []

    def model(task, fields, deadline):
        assert not {"sources", "uid", "quote", "refs"} & fields.keys()
        calls.append(list(fields))
        if len(calls) == 1:
            return {**dict.fromkeys(fields, "English"), "summary": "Summary [1]",
                    "coverage": "1 study included", "paragraph_0_0": "Gained 20%",
                    "sources": [], "refs": [77]}
        return {"paragraph_0_0": "Gained 2%"}

    monkeypatch.setattr(english.engine, "model", model)
    result = english.translate(report, lambda msg: None)
    assert result["model_calls"] == 2 and calls[1] == ["paragraph_0_0"]
    assert report == before
    assert result["sections"][0]["points"][0] == {"text": "Gained 2%", "refs": [1]}
    assert result["sources"][0] == {**report["sources"][0], "kind": "English", "comment": "English"}


def test_abandon_invalid_translation_and_keep_chinese(english, monkeypatch):
    report = sample()
    original = copy.deepcopy(report)
    monkeypatch.setattr(english.engine, "model", lambda *args: {})
    with pytest.raises(ValueError):
        english.translate(report, lambda msg: None)
    assert report == original
    with pytest.raises(ValueError):
        english.translate({"sources": []}, lambda msg: None)
