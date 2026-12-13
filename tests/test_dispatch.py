from collections.abc import Callable
from contextlib import closing
from datetime import date, time
from pathlib import Path
from typing import Any

from home_concierge import database, dispatch
from home_concierge.home_assistant import TodoList
from home_concierge.json_http import HttpError

SHOPPING = TodoList(
    entity_id="todo.shopping_list",
    name="Zakupy",
    supports_due_date=False,
    supports_due_datetime=False,
)
HOME = TodoList(
    entity_id="todo.home", name="Dom", supports_due_date=True, supports_due_datetime=True
)
LISTS = {"todo.home": HOME, "todo.shopping_list": SHOPPING}


def _database_with_task(
    tmp_path: Path,
    due_date: date | None = None,
    due_time: time | None = None,
    todo_entity: str = "todo.shopping_list",
) -> Path:
    path = tmp_path / "home.db"
    with closing(database.connect(path)) as connection, connection:
        database.migrate(connection)
        audio_id = database.insert_audio_chunk(
            connection,
            source="wyoming",
            file_path=tmp_path / "a.wav",
            duration_ms=500,
            sample_rate=16000,
            status="transcribed",
        )
        transcription_id = database.insert_transcription(
            connection,
            audio_chunk_id=audio_id,
            provider="faster-whisper",
            model="small",
            language="pl",
            text="kup mleko jutro",
        )
        database.insert_task(
            connection,
            transcription_id=transcription_id,
            text="Kup mleko",
            todo_entity=todo_entity,
            due_date=due_date,
            due_time=due_time,
        )
    return path


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with closing(database.connect(path)) as connection:
        return [tuple(row) for row in connection.execute(sql)]


def _failing(*args: object) -> None:
    raise HttpError("HTTP 500")


def _process(
    path: Path,
    add_item: Callable[[TodoList, str, date | None, time | None], None],
    notify: Callable[[str], None],
) -> None:
    dispatch.process(
        1,
        database_path=path,
        todo_lists=LISTS,
        add_item=add_item,
        notify=notify,
        notify_target="notify.a,notify.b",
    )


ATTEMPTS = "SELECT action, target, status, error FROM dispatch_attempts ORDER BY id"


def _no_op(*args: object) -> None:
    return None


def test_added_item_is_notified_and_recorded(tmp_path: Path) -> None:
    path = _database_with_task(tmp_path, date(2026, 12, 14), time(10), "todo.home")
    added: list[tuple[str, str, date | None, time | None]] = []
    notified: list[str] = []

    _process(
        path,
        lambda todo, text, day, at: added.append((todo.entity_id, text, day, at)),
        notified.append,
    )

    assert added == [("todo.home", "Kup mleko", date(2026, 12, 14), time(10))]
    assert notified == ["Added to Dom: Kup mleko (2026-12-14 10:00)"]
    assert _rows(path, "SELECT status FROM tasks") == [("dispatched",)]
    assert _rows(path, ATTEMPTS) == [
        ("todo", "todo.home", "succeeded", None),
        ("notify", "notify.a,notify.b", "succeeded", None),
    ]


def test_task_without_known_list_goes_to_first_list(tmp_path: Path) -> None:
    path = _database_with_task(tmp_path)
    with closing(database.connect(path)) as connection, connection:
        connection.execute("UPDATE tasks SET todo_entity = NULL")  # a task from before 002
    added: list[str] = []

    _process(path, lambda todo, *rest: added.append(todo.entity_id), _no_op)

    assert added == ["todo.home"]


def test_failed_item_is_notified_and_task_failed(tmp_path: Path) -> None:
    path = _database_with_task(tmp_path)
    notified: list[str] = []

    _process(path, _failing, notified.append)

    assert notified == ["Could not add: Kup mleko"]
    assert _rows(path, "SELECT status FROM tasks") == [("failed",)]
    assert _rows(path, ATTEMPTS)[0] == ("todo", "todo.shopping_list", "failed", "HTTP 500")


def test_failed_notification_keeps_task_dispatched(tmp_path: Path) -> None:
    path = _database_with_task(tmp_path)

    _process(path, _no_op, _failing)

    assert _rows(path, "SELECT status FROM tasks") == [("dispatched",)]
    assert _rows(path, ATTEMPTS)[1] == ("notify", "notify.a,notify.b", "failed", "HTTP 500")


def test_dispatched_task_is_skipped(tmp_path: Path) -> None:
    path = _database_with_task(tmp_path)
    added: list[str] = []
    _process(path, lambda todo, text, *rest: added.append(text), _no_op)

    _process(path, lambda todo, text, *rest: added.append(text), _no_op)

    assert added == ["Kup mleko"]
    assert len(_rows(path, ATTEMPTS)) == 2
