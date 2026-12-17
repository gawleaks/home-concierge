"""Home Assistant REST API: states and service calls with a long-lived access token."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from functools import partial
from typing import Any

from home_concierge.config import HomeAssistantConfig
from home_concierge.json_http import FetchJson, request_json

TITLE = "Home Concierge"
TIMEOUT_S = 10.0
# TodoListEntityFeature flags in `supported_features`
SET_DUE_DATE_ON_ITEM = 16
SET_DUE_DATETIME_ON_ITEM = 32


@dataclass(frozen=True, slots=True, kw_only=True)
class TodoList:
    """A todo list entity and its features.

    The Shopping List integration supports neither; Local To-do supports both.
    """

    entity_id: str
    name: str
    supports_due_date: bool
    supports_due_datetime: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class HomeAssistant:
    """Connection to one Home Assistant instance.

    `fetch` sends the JSON requests, e.g. `partial(json_http.request_json, timeout=10)`.
    """

    url: str
    token: str
    fetch: FetchJson

    def state(self, entity_id: str) -> Any:  # JSON reply
        """`GET /api/states/<entity_id>`: `{"state": ..., "attributes": {...}}`."""
        return self.fetch(f"{self.url.rstrip('/')}/api/states/{entity_id}", self._auth(), None)

    def call_service(self, domain: str, service: str, data: Mapping[str, Any]) -> Any:  # JSON reply
        """`POST /api/services/<domain>/<service>` with `data`; returns the JSON reply."""
        url = f"{self.url.rstrip('/')}/api/services/{domain}/{service}"
        return self.fetch(url, self._auth(), dict(data))

    def notify(self, entities: tuple[str, ...], message: str) -> None:
        """Send `message` with `notify.send_message` to the notify entities."""
        self.call_service(
            "notify",
            "send_message",
            {"entity_id": list(entities), "title": TITLE, "message": message},
        )

    def notify_shortcut(self, service: str, message: str, shortcut: Mapping[str, str]) -> None:
        """Send `message` with the Companion app action `notify.<service>`.

        Only this action accepts `data`, which `notify.send_message` does not. Tapping the
        notification runs the iOS Shortcut given by `shortcut` (see `shortcut_data`).
        """
        self.call_service(
            "notify",
            service,
            {"title": TITLE, "message": message, "data": {"shortcut": dict(shortcut)}},
        )

    def todo_list(self, entity_id: str) -> TodoList:
        """Name and due date support of a todo list, from its state."""
        attributes = self.state(entity_id).get("attributes", {})
        features = attributes.get("supported_features", 0)
        return TodoList(
            entity_id=entity_id,
            name=attributes.get("friendly_name", entity_id),
            supports_due_date=bool(features & SET_DUE_DATE_ON_ITEM),
            supports_due_datetime=bool(features & SET_DUE_DATETIME_ON_ITEM),
        )

    def add_todo_item(
        self, todo: TodoList, text: str, due_date: date | None, due_time: time | None
    ) -> None:
        """Add an item with `todo.add_item`."""
        self.call_service("todo", "add_item", todo_item(todo, text, due_date, due_time))

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def todo_item(
    todo: TodoList, text: str, due_date: date | None, due_time: time | None
) -> dict[str, str]:
    """`todo.add_item` data. What the list cannot store goes into the item text.

    For example, for "Iść do lekarza" on 2026-12-14 at 10:00: `due_datetime` on a list
    with times, `due_date` and "Iść do lekarza (10:00)" on a list with dates only,
    "Iść do lekarza (2026-12-14 10:00)" on a list with neither.
    """
    item = {"entity_id": todo.entity_id}
    clock = "" if due_time is None else f"{due_time:%H:%M}"
    if due_date is None:
        return item | {"item": text}
    if due_time is not None and todo.supports_due_datetime:
        return item | {"item": text, "due_datetime": f"{due_date.isoformat()} {clock}:00"}
    if todo.supports_due_date:
        suffix = f" ({clock})" if clock else ""
        return item | {"item": text + suffix, "due_date": due_date.isoformat()}
    return item | {"item": f"{text} ({' '.join(filter(None, [due_date.isoformat(), clock]))})"}


def shortcut_data(name: str, text: str, due: datetime | None) -> dict[str, str]:
    """`data.shortcut` that runs the iOS Shortcut `name` with one JSON text as its input.

    The Companion app passes these keys to `shortcuts://x-callback-url/run-shortcut`.
    For example: `{"name": "Dodaj przypomnienie", "input": "text",
    "text": '{"text": "Iść do lekarza", "due": "2026-12-14 10:00"}'}`.
    """
    payload = {"text": text} | ({} if due is None else {"due": f"{due:%Y-%m-%d %H:%M}"})
    return {"name": name, "input": "text", "text": json.dumps(payload, ensure_ascii=False)}


def connect(config: HomeAssistantConfig, env: Mapping[str, str]) -> HomeAssistant:
    """Client for the configured instance, with the token from the environment."""
    return HomeAssistant(
        url=config.url,
        token=env[config.token_env],
        fetch=partial(request_json, timeout=TIMEOUT_S),
    )
