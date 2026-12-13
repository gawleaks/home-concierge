from collections.abc import Mapping
from datetime import date, time

import pytest

from home_concierge.home_assistant import HomeAssistant, TodoList, todo_item


def test_notify_calls_send_message_with_token() -> None:
    calls: list[tuple[str, Mapping[str, str], object]] = []

    def fetch(url: str, headers: Mapping[str, str], body: object | None) -> object:
        calls.append((url, headers, body))
        return []

    ha = HomeAssistant(url="http://ha:8123/", token="secret", fetch=fetch)
    ha.notify(("notify.phone",), "Added to Zakupy: Kup mleko")

    assert calls == [
        (
            "http://ha:8123/api/services/notify/send_message",
            {"Authorization": "Bearer secret"},
            {
                "entity_id": ["notify.phone"],
                "title": "Home Concierge",
                "message": "Added to Zakupy: Kup mleko",
            },
        )
    ]


def test_todo_list_from_state() -> None:
    def fetch(url: str, headers: Mapping[str, str], body: object | None) -> object:
        assert url == "http://ha:8123/api/states/todo.shopping_list"
        return {"attributes": {"friendly_name": "Zakupy", "supported_features": 15}}

    ha = HomeAssistant(url="http://ha:8123", token="secret", fetch=fetch)

    assert ha.todo_list("todo.shopping_list") == SHOPPING


SHOPPING = TodoList(
    entity_id="todo.shopping_list",
    name="Zakupy",
    supports_due_date=False,
    supports_due_datetime=False,
)
DATES = TodoList(
    entity_id="todo.dates", name="Daty", supports_due_date=True, supports_due_datetime=False
)
TIMES = TodoList(
    entity_id="todo.times", name="Czasy", supports_due_date=True, supports_due_datetime=True
)
DAY, TEN = date(2026, 12, 14), time(10, 0)


@pytest.mark.parametrize(
    ("todo", "due_date", "due_time", "expected"),
    [
        (TIMES, None, None, {"item": "Lekarz"}),
        (TIMES, DAY, TEN, {"item": "Lekarz", "due_datetime": "2026-12-14 10:00:00"}),
        (TIMES, DAY, None, {"item": "Lekarz", "due_date": "2026-12-14"}),
        (DATES, DAY, TEN, {"item": "Lekarz (10:00)", "due_date": "2026-12-14"}),
        (SHOPPING, DAY, TEN, {"item": "Lekarz (2026-12-14 10:00)"}),
        (SHOPPING, DAY, None, {"item": "Lekarz (2026-12-14)"}),
    ],
)
def test_todo_item_keeps_what_the_list_cannot_store_in_the_text(
    todo: TodoList, due_date: date | None, due_time: time | None, expected: dict[str, str]
) -> None:
    assert todo_item(todo, "Lekarz", due_date, due_time) == {"entity_id": todo.entity_id} | expected
