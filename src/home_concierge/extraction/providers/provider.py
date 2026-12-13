"""The contract of an LLM provider, and model selection."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class ProviderError(Exception):
    """The provider cannot list its models, or the configured model is not available."""


@dataclass(frozen=True, slots=True)
class Model:
    """A model that this app can use, and the URL of its chat completions endpoint."""

    id: str
    chat_completions_url: str


class Provider(Protocol):
    """An LLM service with an OpenAI-compatible chat completions API."""

    def models(self) -> list[Model]:
        """Models that this app can use: chat models with structured (JSON) output."""
        ...

    def headers(self, session_id: str | None = None) -> dict[str, str]:
        """HTTP headers for a request, for example the API key.

        Args:
            session_id: Stable ID of one conversation (one transcription), for providers
                that route or cache by session. None for requests outside a conversation.
        """
        ...


def bearer(api_key: str | None) -> dict[str, str]:
    """`Authorization` header for an API key; no header without a key."""
    return {} if api_key is None else {"Authorization": f"Bearer {api_key}"}


def select_model(models: Sequence[Model], wanted: str | None) -> Model:
    """The configured model, or the first model when none is configured.

    Raises:
        ProviderError: no models, or `wanted` is not in `models`.
    """
    if not models:
        raise ProviderError("the provider has no usable models")
    if wanted is None:
        return models[0]
    found = next((model for model in models if model.id == wanted), None)
    if found is None:
        available = ", ".join(model.id for model in models)
        raise ProviderError(f"model {wanted!r} is not available; available: {available}")
    return found
