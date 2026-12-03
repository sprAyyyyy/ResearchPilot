"""Offline checks for the installed package and supported Python runtime."""

import sqlite3
from contextlib import closing
from importlib.metadata import version

import pytest

from researchpilot.config import load_settings


def test_installed_package_and_offline_defaults():
    assert version("researchpilot")
    settings = load_settings({})

    assert settings.llm_provider is None
    assert settings.llm_model is None
    assert settings.openai_api_key is None
    assert settings.openalex_api_key is None
    assert settings.allow_cloud_private_input is False
    assert settings.max_model_calls == 8
    assert settings.max_tool_calls == 12
    assert settings.max_research_retries == 2
    assert settings.run_timeout_seconds == 180


def test_configuration_overrides_and_key_repr():
    settings = load_settings(
        {
            "LLM_PROVIDER": "example-provider",
            "LLM_MODEL": "example-model",
            "OPENAI_API_KEY": "test-openai-placeholder",
            "OPENALEX_API_KEY": "test-openalex-placeholder",
            "ALLOW_CLOUD_PRIVATE_INPUT": "true",
            "MAX_MODEL_CALLS": "3",
            "MAX_TOOL_CALLS": "4",
            "MAX_RESEARCH_RETRIES": "0",
            "RUN_TIMEOUT_SECONDS": "30",
        }
    )

    assert settings.llm_provider == "example-provider"
    assert settings.llm_model == "example-model"
    assert settings.openai_api_key == "test-openai-placeholder"
    assert settings.openalex_api_key == "test-openalex-placeholder"
    assert "test-openai-placeholder" not in repr(settings)
    assert "test-openalex-placeholder" not in repr(settings)
    assert settings.allow_cloud_private_input is True
    assert settings.max_model_calls == 3
    assert settings.max_tool_calls == 4
    assert settings.max_research_retries == 0
    assert settings.run_timeout_seconds == 30


def test_process_environment_is_read_on_demand(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "first-model")
    assert load_settings().llm_model == "first-model"
    monkeypatch.setenv("LLM_MODEL", "second-model")
    assert load_settings().llm_model == "second-model"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ALLOW_CLOUD_PRIVATE_INPUT", "maybe"),
        ("MAX_MODEL_CALLS", "zero"),
        ("MAX_TOOL_CALLS", "0"),
        ("MAX_RESEARCH_RETRIES", "-1"),
        ("RUN_TIMEOUT_SECONDS", "-5"),
    ],
)
def test_invalid_configuration_reports_the_variable(name, value):
    with pytest.raises(ValueError, match=name):
        load_settings({name: value})


def test_sqlite_round_trip():
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE smoke (id INTEGER PRIMARY KEY, value TEXT)")
        database.execute("INSERT INTO smoke VALUES (?, ?)", (1, "ok"))
        assert database.execute("SELECT value FROM smoke WHERE id = ?", (1,)).fetchone() == ("ok",)
