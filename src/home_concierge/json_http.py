"""JSON over HTTP with the stdlib: one function for the LLM and Home Assistant APIs."""

import json
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

type FetchJson = Callable[[str, Mapping[str, str], object | None], Any]
"""`(url, headers, body)` -> parsed JSON reply. GET when body is None, else POST."""


class HttpError(Exception):
    """The request failed: no connection, timeout, HTTP error status or reply not JSON."""


def request_json(
    url: str, headers: Mapping[str, str], body: object | None = None, *, timeout: float
) -> Any:  # parsed JSON has no static type
    """Send a JSON request and return the parsed JSON reply (None for an empty reply).

    Bind `timeout` with `functools.partial` to get a `FetchJson`.

    Raises:
        HttpError: with the URL and the reason; the reply text is cut to 200 characters.
    """
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url,
        data=data,
        method="GET" if data is None else "POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            # Cloudflare (opencode.ai) bans the default "Python-urllib/3.x" agent: error 1010.
            "User-Agent": "home-concierge",
            **headers,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:200]
        raise HttpError(f"{url}: HTTP {error.code}: {detail}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise HttpError(f"{url}: {error}") from error
    try:
        return json.loads(raw) if raw else None
    except json.JSONDecodeError as error:
        raise HttpError(f"{url}: reply is not JSON: {raw[:200]!r}") from error
