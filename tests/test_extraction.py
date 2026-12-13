import json
from collections.abc import Mapping
from contextlib import closing
from datetime import date, time
from pathlib import Path
from typing import Any

import pytest

from home_concierge import database
from home_concierge.config import TodoListConfig
from home_concierge.extraction import tasks, worker
from home_concierge.extraction.providers.provider import Model
from home_concierge.extraction.tasks import ReplyError, Task
from home_concierge.json_http import HttpError

MODEL = Model("m", "http://llm/v1/chat/completions")
LISTS = (
    TodoListConfig(entity="todo.home", description="Everything that is not shopping"),
    TodoListConfig(entity="todo.shopping_list", description="Things to buy"),
)
ENTITIES = [todo.entity for todo in LISTS]


def _reply(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def _item(text: str, todo: str = "todo.home", day: str | None = None, at: str | None = None):
    return {"text": text, "list": todo, "due_date": day, "due_time": at}


def test_request_has_date_lists_transcript_and_schema() -> None:
    body = tasks.request_body("kup mleko jutro", MODEL, date(2026, 12, 13), LISTS)

    prompt = body["messages"][0]["content"]
    assert body["model"] == "m"
    assert "Sunday, 2026-12-13" in prompt
    assert "- todo.shopping_list: Things to buy" in prompt
    assert body["messages"][1] == {"role": "user", "content": "kup mleko jutro"}
    task_schema = body["response_format"]["json_schema"]["schema"]["properties"]["tasks"]
    assert task_schema["items"]["properties"]["list"]["enum"] == ENTITIES


def test_parse_reply() -> None:
    tasks_json = [
        _item("Kup mleko", "todo.shopping_list", "2026-12-14"),
        _item(" Iść do lekarza ", day="2026-12-14", at="10:00"),
        _item("Zadzwoń do mamy"),
    ]
    content = f"```json\n{json.dumps({'tasks': tasks_json})}\n```"

    assert tasks.parse_reply(_reply(content), ENTITIES) == [
        Task(text="Kup mleko", todo_entity="todo.shopping_list", due_date=date(2026, 12, 14)),
        Task(
            text="Iść do lekarza",
            todo_entity="todo.home",
            due_date=date(2026, 12, 14),
            due_time=time(10, 0),
        ),
        Task(text="Zadzwoń do mamy", todo_entity="todo.home"),
    ]
    assert tasks.parse_reply(_reply('{"tasks": []}'), ENTITIES) == []


@pytest.mark.parametrize(
    "reply",
    [
        {"choices": []},
        _reply("no JSON here"),
        _reply('{"items": []}'),
        _reply(json.dumps({"tasks": [_item("")]})),
        _reply(json.dumps({"tasks": [_item("x", day="jutro")]})),
        _reply(json.dumps({"tasks": [_item("x", day="2026-12-14", at="25:00")]})),
        _reply(json.dumps({"tasks": [_item("x", at="10:00")]})),  # time without a day
        _reply(json.dumps({"tasks": [_item("x", todo="todo.unknown")]})),
        _reply(json.dumps({"tasks": [{"text": "x"}]})),  # no list
        _reply('{"tasks": [{"text": 1, "list": "todo.home"}]}'),
        _reply('{"tasks": "kup mleko"}'),
    ],
)
def test_invalid_reply_is_rejected(reply: dict[str, Any]) -> None:
    with pytest.raises(ReplyError):
        tasks.parse_reply(reply, ENTITIES)


def test_extract_posts_to_model_url_with_provider_headers() -> None:
    calls: list[tuple[str, Mapping[str, str], Any]] = []

    def fetch(url: str, headers: Mapping[str, str], body: object | None) -> object:
        calls.append((url, headers, body))
        return _reply(json.dumps({"tasks": [_item("Kup mleko", "todo.shopping_list")]}))

    class FakeProvider:
        def models(self) -> list[Model]:
            return [MODEL]

        def headers(self, session_id: str | None = None) -> dict[str, str]:
            return {"Authorization": "Bearer key", "session": str(session_id)}

    found = tasks.extract(
        "kup mleko",
        provider=FakeProvider(),
        model=MODEL,
        fetch=fetch,
        today=date(2026, 12, 13),
        session_id="s1",
        todo_lists=LISTS,
    )

    assert found == [Task(text="Kup mleko", todo_entity="todo.shopping_list")]
    [(url, headers, _)] = calls
    assert url == MODEL.chat_completions_url
    assert headers == {"Authorization": "Bearer key", "session": "s1"}


# The worker's processing of one transcription, with a real SQLite database.


def _database_with_transcription(tmp_path: Path, text: str = "kup mleko i chleb") -> Path:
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
        database.insert_transcription(
            connection,
            audio_chunk_id=audio_id,
            provider="faster-whisper",
            model="small",
            language="pl",
            text=text,
        )
    return path


def _rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with closing(database.connect(path)) as connection:
        return [tuple(row) for row in connection.execute(sql)]


def _process(path: Path, extract: Any, published: list[int], notified: list[str]) -> None:
    worker.process(
        1, database_path=path, extract=extract, publish=published.append, notify=notified.append
    )


def test_tasks_are_stored_and_published(tmp_path: Path) -> None:
    path = _database_with_transcription(tmp_path)
    published: list[int] = []
    notified: list[str] = []
    found = [
        Task(text="Kup mleko", todo_entity="todo.shopping_list", due_date=date(2026, 12, 14)),
        Task(
            text="Lekarz", todo_entity="todo.home", due_date=date(2026, 12, 14), due_time=time(10)
        ),
    ]

    _process(path, lambda text: found, published, notified)

    columns = "id, transcription_id, text, todo_entity, due_date, due_time, status"
    assert _rows(path, f"SELECT {columns} FROM tasks") == [
        (1, 1, "Kup mleko", "todo.shopping_list", "2026-12-14", None, "pending"),
        (2, 1, "Lekarz", "todo.home", "2026-12-14", "10:00", "pending"),
    ]
    assert _rows(path, "SELECT status FROM transcriptions") == [("extracted",)]
    assert (published, notified) == ([1, 2], [])


def test_no_tasks_is_recorded_and_notified(tmp_path: Path) -> None:
    path = _database_with_transcription(tmp_path, "jaka jest pogoda")
    published: list[int] = []
    notified: list[str] = []

    _process(path, lambda text: [], published, notified)

    assert _rows(path, "SELECT status, error FROM transcriptions") == [("no_tasks", None)]
    assert (published, notified) == ([], ["No task found in: jaka jest pogoda"])


@pytest.mark.parametrize("error", [HttpError("timeout"), ReplyError("invalid LLM reply")])
def test_failed_extraction_is_recorded_and_notified(tmp_path: Path, error: Exception) -> None:
    path = _database_with_transcription(tmp_path)
    published: list[int] = []
    notified: list[str] = []

    def failing(text: str) -> list[Task]:
        raise error

    _process(path, failing, published, notified)

    assert _rows(path, "SELECT status, error FROM transcriptions") == [("failed", str(error))]
    assert (published, notified) == ([], ["Could not process: kup mleko i chleb"])


def test_processed_transcription_is_skipped(tmp_path: Path) -> None:
    path = _database_with_transcription(tmp_path)
    published: list[int] = []
    notified: list[str] = []
    _process(path, lambda text: [Task(text="Kup mleko", todo_entity="t")], published, notified)

    _process(path, lambda text: [Task(text="again", todo_entity="t")], published, notified)

    assert _rows(path, "SELECT text FROM tasks") == [("Kup mleko",)]
    assert published == [1]


def test_notification_failure_is_only_logged() -> None:
    def broken_send(message: str) -> None:
        raise HttpError("HA down")

    worker.notify_logging_errors(broken_send, "No task found in: x")  # does not raise
