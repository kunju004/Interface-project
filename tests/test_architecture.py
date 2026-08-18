import inspect

import capability_runtime.replay as replay_module
from capability_runtime.providers.gemini_provider import (
    GeminiDecisionProvider,
    _action_decision_json_schema,
)
from capability_runtime.providers.scripted import ScriptedDecisionProvider


def test_replay_module_has_no_model_provider_dependency() -> None:
    source = inspect.getsource(replay_module)
    assert "OpenAIDecisionProvider" not in source
    assert "GeminiDecisionProvider" not in source
    assert "responses.parse" not in source
    assert "generate_content" not in source


def test_offline_provider_is_unambiguously_labeled() -> None:
    provider = ScriptedDecisionProvider()
    assert provider.name == "scripted-test-double"
    assert provider.model is None


def test_free_live_provider_is_explicit_and_lazy_loaded() -> None:
    provider = GeminiDecisionProvider(model="gemini-2.5-flash")
    assert provider.name == "gemini-generate-content"
    assert provider.model == "gemini-2.5-flash"
    assert provider._client is None


def test_gemini_structured_output_uses_portable_json_schema() -> None:
    schema = _action_decision_json_schema()
    assert schema["type"] == "object"
    assert "additionalProperties" not in schema
    assert set(schema["required"]) == {"kind", "reason"}
    assert "finish" in schema["properties"]["kind"]["enum"]
