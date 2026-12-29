"""Offline routing regression tests with synthetic provider and model responses."""
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def pipeline(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from live_review import engine, refresh

    state = SimpleNamespace(engine=engine, refresh=refresh.refresh, calls=[], searches=[],
                            choice="education", medical=["TITLE_ABS:sample"])
    abstract = "This is synthetic sample text for local offline routing tests only. " * 3

    def medical_page(self, query, cursor):
        state.searches.append(("Europe PMC", query, None))
        item = dict(pmid="701", source="MED", title="Sample medical record", abstractText=abstract)
        return {"hitCount": 1, "resultList": {"result": [item]}}

    def broad_page(self, provider, params):
        phrase = params.get("query.bibliographic", params.get("search"))
        state.searches.append((provider, phrase, params.get("filter")))
        if provider == "Crossref":
            item = {"DOI": "10.1234/sample", "title": ["Sample broad record"],
                    "abstract": abstract, "type": "journal-article"}
            return {"message": {"items": [item], "total-results": 1}}
        assert provider == "OpenAlex"
        return {"meta": {"count": 0}, "results": []}

    def model(prompt, data, deadline, *, effort):
        state.calls.append((prompt, data))
        if prompt == engine.ROUTE:
            assert set(data["choices"]) == set(engine.DISCIPLINES) - {"auto"}
            return {"discipline": state.choice}
        if prompt == engine.PLAN:
            return {"queries": ["TITLE_ABS:sample"], "terms": ["sample"]}
        if prompt == engine.BROAD_PLAN:
            return {"queries": ["sample learning strategy"], "medical": state.medical, "terms": ["sample"]}
        if prompt in (engine.FOLLOW, engine.BROAD_FOLLOW):
            return {"queries": []}
        if prompt == engine.SCREEN:
            return {"include": [[row[0], "direct", "离线测试"] for row in data["records"]]}
        assert prompt == engine.WRITE
        return {"title": "离线测试", "summary": "合成资料[1]。",
                "sources": [{"id": 1, "anchor": 1, "kind": "测试", "comment": "合成资料"}],
                "sections": [{"heading": "比较", "points": [{"text": "合成资料", "refs": [1]}]}]}

    def block_http(*args, **kwargs):
        pytest.fail("Unexpected network request")

    monkeypatch.setattr(engine.httpx.Client, "send", block_http)
    monkeypatch.setattr(engine.Catalog, "_page", medical_page)
    monkeypatch.setattr(engine.BroadCatalog, "_request", broad_page)
    monkeypatch.setattr(engine, "model", model)
    return state


@pytest.mark.parametrize(("requested", "selected", "providers"), [
    ("auto", "education", ["Crossref", "OpenAlex"]),
    ("auto", "biomed", ["Europe PMC"]),
    ("biomed", "biomed", ["Europe PMC"]),
    ("computing", "computing", ["Crossref", "OpenAlex"]),
    ("psychology", "psychology", ["Europe PMC", "Crossref", "OpenAlex"]),
])
def test_investigate_routes_and_retains_focus(pipeline, requested, selected, providers):
    engine = pipeline.engine
    pipeline.choice = selected
    report = engine.investigate("Sample question", print, discipline=requested, focus="  细分主题  ")
    assert report["requested_discipline"] == requested
    assert report["discipline"] == selected
    settings = engine.DISCIPLINES[selected]
    assert report["discipline_label"] == settings["label"]
    assert report["review_priorities"] == settings["hint"]
    assert report["focus"] == "细分主题"
    assert [s[0] for s in pipeline.searches] == providers
    assert [q["provider"] for q in report["queries"]] == providers
    assert report["index"] == "、".join(providers)
    assert report["review_status"] == "complete"
    assert report["sources"][0]["provider"] in providers
    assert {r["provider"] for r in report["library"]} == set(providers) - {"OpenAlex"}
    steps = [engine.ROUTE] if requested == "auto" else []
    steps += [engine.PLAN, engine.FOLLOW] if selected == "biomed" else [engine.BROAD_PLAN, engine.BROAD_FOLLOW]
    assert [p for p, _ in pipeline.calls] == steps + [engine.SCREEN, engine.WRITE]
    for prompt, data in pipeline.calls:
        assert data["focus"] == report["focus"]
        if prompt != engine.ROUTE:
            assert data["discipline"] == settings["label"]
            assert data["review_priorities"] == settings["hint"]
            assert data["medical_extension"] is (selected == "psychology")


def test_invalid_route_warns_and_mixed_search_can_omit_medical(pipeline):
    pipeline.choice = ["unknown"]
    pipeline.medical = []
    result = pipeline.engine.investigate("Sample question", print)
    assert result["discipline"] == "interdisciplinary"
    assert any("自动识别" in message for message in result["warnings"])
    assert [s[0] for s in pipeline.searches] == ["Crossref", "OpenAlex"]


@pytest.mark.parametrize(("discipline", "focus"), [
    ("unknown", ""), ("auto", "a\nb"), ("education", "界" * 81), ("computing", None),
])
def test_invalid_settings_fail_before_planning(pipeline, discipline, focus):
    with pytest.raises(ValueError):
        pipeline.engine.investigate("Sample question", print, discipline=discipline, focus=focus)
    assert not pipeline.calls and not pipeline.searches


def test_refresh_preserves_provider_order_filters_and_resolved_discipline(pipeline):
    previous = dict(question="Sample question", requested_discipline="auto", discipline="education",
                    focus="课堂研究", terms=["sample"], queries=[
                        dict(provider="OpenAlex", query="sample learning strategy"),
                        dict(provider="Crossref", query="sample learning strategy", abstract_only=False),
                        dict(provider="Crossref", query="sample classroom strategy", abstract_only=True),
                    ])
    result = pipeline.refresh(previous, print)
    assert pipeline.searches == [
        ("OpenAlex", "sample learning strategy", None),
        ("Crossref", "sample learning strategy", None),
        ("Crossref", "sample classroom strategy", "has-abstract:true"),
    ]
    assert result["discipline"] == "education"
    assert result["focus"] == "课堂研究"
    assert [p for p, _ in pipeline.calls] == [pipeline.engine.SCREEN, pipeline.engine.WRITE]
    for _, data in pipeline.calls:
        assert data["focus"] == "课堂研究"
        assert data["discipline"] == result["discipline_label"]


def test_refresh_legacy_report_defaults_to_biomed(pipeline):
    prior = dict(question="Sample question", terms=["sample"], queries=[dict(query="TITLE_ABS:sample")])
    result = pipeline.refresh(prior, print)
    assert result["discipline"] == "biomed"
    assert pipeline.searches == [("Europe PMC", "TITLE_ABS:sample", None)]
    assert [p for p, _ in pipeline.calls] == [pipeline.engine.SCREEN, pipeline.engine.WRITE]
