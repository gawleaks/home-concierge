"""OpenCode Go: each model in `/models` gives its own API and chat completions URL."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from home_concierge.extraction.providers.provider import Model, ProviderError, bearer
from home_concierge.json_http import FetchJson, HttpError


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenCode:
    """Provider for `https://opencode.ai/inference/go/v1`."""

    base_url: str
    api_key: str | None
    fetch: FetchJson

    def models(self) -> list[Model]:
        """Chat models served on chat completions with structured output."""
        try:
            reply = self.fetch(f"{self.base_url}/models", self.headers(), None)
        except HttpError as error:
            raise ProviderError(f"cannot list models: {error}") from error
        return [_model(entry) for entry in reply.get("data", []) if _usable(entry)]

    def headers(self, session_id: str | None = None) -> dict[str, str]:
        """Bearer API key, and `x-opencode-session`: chat completions need it (HTTP 400
        `MissingSessionID` without it)."""
        session = {} if session_id is None else {"x-opencode-session": session_id}
        return bearer(self.api_key) | session


def _usable(entry: Mapping[str, Any]) -> bool:
    """Only chat models with JSON output that recommend the chat completions API."""
    return (
        entry.get("type") == "chat"
        and entry.get("recommended_api") == "chat-completions"
        and entry.get("capabilities", {}).get("structured_output") is True
        and "base_url" in entry.get("api", {}).get("chat-completions", {})
    )


def _model(entry: Mapping[str, Any]) -> Model:
    """Model from one `/models` entry, e.g. base URL `.../go/openai/v1`."""
    base_url = entry["api"]["chat-completions"]["base_url"].rstrip("/")
    return Model(id=entry["id"], chat_completions_url=f"{base_url}/chat/completions")
