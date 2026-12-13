"""Local llama.cpp server (`llama-server`): every model uses `<base_url>/chat/completions`."""

from dataclasses import dataclass

from home_concierge.extraction.providers.provider import Model, ProviderError, bearer
from home_concierge.json_http import FetchJson, HttpError


@dataclass(frozen=True, slots=True, kw_only=True)
class LlamaCpp:
    """Provider for `http://<host>:8080/v1`. The API key is optional (`--api-key`)."""

    base_url: str
    api_key: str | None
    fetch: FetchJson

    def models(self) -> list[Model]:
        """The loaded models; `/models` gives only their IDs."""
        try:
            reply = self.fetch(f"{self.base_url}/models", self.headers(), None)
        except HttpError as error:
            raise ProviderError(f"cannot list models: {error}") from error
        url = f"{self.base_url.rstrip('/')}/chat/completions"
        return [Model(id=entry["id"], chat_completions_url=url) for entry in reply.get("data", [])]

    def headers(self, session_id: str | None = None) -> dict[str, str]:
        """Bearer API key, when the server has one. llama.cpp has no sessions."""
        return bearer(self.api_key)
