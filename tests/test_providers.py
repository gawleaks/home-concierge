from collections.abc import Mapping
from typing import Any, get_args

import pytest

from home_concierge.config import LlmConfig
from home_concierge.extraction.providers import PROVIDERS, LlamaCpp, OpenCode
from home_concierge.extraction.providers.provider import Model, ProviderError, select_model
from home_concierge.json_http import HttpError


def _opencode_entry(model_id: str, **changes: Any) -> dict[str, Any]:
    """A `/models` entry in the OpenCode Go format, cut to the fields that matter."""
    entry: dict[str, Any] = {
        "id": model_id,
        "type": "chat",
        "capabilities": {"structured_output": True},
        "api": {
            "chat-completions": {"base_url": "https://opencode.ai/inference/go/openai/v1"},
            "responses": {"base_url": "https://opencode.ai/inference/go/openai/v1"},
        },
        "recommended_api": "chat-completions",
    }
    return entry | changes


def _fetch_returning(reply: object, calls: list[tuple[str, Mapping[str, str]]]) -> Any:
    def fetch(url: str, headers: Mapping[str, str], body: object | None) -> object:
        calls.append((url, headers))
        return reply

    return fetch


def test_opencode_keeps_chat_completions_models_with_json_output() -> None:
    calls: list[tuple[str, Mapping[str, str]]] = []
    reply = {
        "data": [
            _opencode_entry("deepseek-v4-pro"),
            _opencode_entry("responses-only", recommended_api="responses"),
            _opencode_entry("no-json", capabilities={"structured_output": False}),
            _opencode_entry("embedder", type="embedding"),
        ]
    }
    provider = OpenCode(
        base_url="https://opencode.ai/inference/go/v1",
        api_key="key",
        fetch=_fetch_returning(reply, calls),
    )

    assert provider.models() == [
        Model("deepseek-v4-pro", "https://opencode.ai/inference/go/openai/v1/chat/completions")
    ]
    assert calls == [
        ("https://opencode.ai/inference/go/v1/models", {"Authorization": "Bearer key"})
    ]


def test_llamacpp_uses_base_url_and_no_key() -> None:
    calls: list[tuple[str, Mapping[str, str]]] = []
    provider = LlamaCpp(
        base_url="http://llm:8080/v1",
        api_key=None,
        fetch=_fetch_returning({"data": [{"id": "qwen3"}]}, calls),
    )

    assert provider.models() == [Model("qwen3", "http://llm:8080/v1/chat/completions")]
    assert calls == [("http://llm:8080/v1/models", {})]


def test_model_list_failure_is_a_provider_error() -> None:
    def failing(url: str, headers: Mapping[str, str], body: object | None) -> object:
        raise HttpError("connection refused")

    with pytest.raises(ProviderError, match="connection refused"):
        LlamaCpp(base_url="http://llm:8080/v1", api_key=None, fetch=failing).models()


def test_select_model() -> None:
    models = [Model("a", "u"), Model("b", "u")]

    assert select_model(models, "b") == models[1]
    assert select_model(models, None) == models[0]
    with pytest.raises(ProviderError, match="available: a, b"):
        select_model(models, "c")
    with pytest.raises(ProviderError, match="no usable models"):
        select_model([], None)


def test_config_provider_names_match_providers() -> None:
    assert set(get_args(LlmConfig.__annotations__["provider"])) == PROVIDERS.keys()


def test_opencode_sends_session_only_in_a_conversation() -> None:
    provider = OpenCode(base_url="u", api_key="key", fetch=_fetch_returning({}, []))

    assert provider.headers() == {"Authorization": "Bearer key"}
    assert provider.headers("s1") == {"Authorization": "Bearer key", "x-opencode-session": "s1"}
