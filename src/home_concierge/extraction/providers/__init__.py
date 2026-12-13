"""LLM providers, by their name in the `[llm]` config section."""

from home_concierge.extraction.providers.llamacpp import LlamaCpp
from home_concierge.extraction.providers.opencode import OpenCode

PROVIDERS = {"opencode": OpenCode, "llamacpp": LlamaCpp}
