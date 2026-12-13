"""Tasks from a transcript: the LLM request and the validation of its reply."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, time
from typing import Any

from home_concierge.config import TodoListConfig
from home_concierge.extraction.providers.provider import Model, Provider
from home_concierge.json_http import FetchJson


class ReplyError(Exception):
    """The LLM reply does not match the tasks schema."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Task:
    """One thing to do, and the todo list entity it goes to.

    `due_date` is set when the command names a day; `due_time` when it also names a time.
    """

    text: str
    todo_entity: str
    due_date: date | None = None
    due_time: time | None = None


PROMPT = """\
You turn the transcript of a voice command into todo list tasks.
Today is {weekday}, {today}.

Todo lists (entity: what goes there):
{lists}

Rules:
- One task for each separate thing to do.
- Keep the language of the transcript. Write each task as a short command, without date and
  time words.
- Set list to the entity of the list that fits the task best.
- Set due_date (YYYY-MM-DD) only when the command names a day, for example "jutro" or
  "w piątek". Count relative days from today.
- Set due_time (HH:MM, 24-hour) only when the command names a time, for example "o 15" or
  "o dziesiątej". If it names a time but no day, set due_date to today.
- Set the fields you do not set to null.
- If the transcript has no task, return an empty list.

Reply only with JSON:
{{"tasks": [{{"text": "...", "list": "<entity>", "due_date": "YYYY-MM-DD" or null,
"due_time": "HH:MM" or null}}]}}"""


def schema(entities: Sequence[str]) -> dict[str, Any]:
    """JSON schema of the reply; `list` must be one of `entities`."""
    nullable_string = {"type": ["string", "null"]}
    return {
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "list": {"type": "string", "enum": list(entities)},
                        "due_date": nullable_string | {"description": "YYYY-MM-DD"},
                        "due_time": nullable_string | {"description": "HH:MM"},
                    },
                    "required": ["text", "list", "due_date", "due_time"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["tasks"],
        "additionalProperties": False,
    }


def request_body(
    transcript: str, model: Model, today: date, todo_lists: Sequence[TodoListConfig]
) -> dict[str, Any]:
    """Chat completions request with the date, the lists, the transcript and the schema."""
    lists = "\n".join(f"- {todo.entity}: {todo.description}" for todo in todo_lists)
    prompt = PROMPT.format(weekday=today.strftime("%A"), today=today.isoformat(), lists=lists)
    entities = [todo.entity for todo in todo_lists]
    return {
        "model": model.id,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": transcript},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "tasks", "strict": True, "schema": schema(entities)},
        },
    }


def parse_reply(reply: Mapping[str, Any], entities: Sequence[str]) -> list[Task]:
    """Tasks from a chat completions reply; each task's list must be one of `entities`.

    Text around the JSON object (for example a ```json fence) is ignored.

    Raises:
        ReplyError: no message content, no JSON object, or tasks that do not match the schema.
    """
    try:
        content: str = reply["choices"][0]["message"]["content"]
        data = json.loads(content[content.index("{") : content.rindex("}") + 1])
        return [_task(item, entities) for item in data["tasks"]]
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as error:
        raise ReplyError(f"invalid LLM reply: {error!r}: {str(reply)[:200]}") from error


def _task(item: Mapping[str, Any], entities: Sequence[str]) -> Task:
    """One validated task; raises ValueError, TypeError or AttributeError when not valid."""
    text, todo_entity = item["text"].strip(), item["list"]
    due_date, due_time = item.get("due_date"), item.get("due_time")
    if not text:
        raise ValueError("empty task text")
    if todo_entity not in entities:
        raise ValueError(f"unknown list {todo_entity!r}")
    if due_time is not None and due_date is None:
        raise ValueError("due_time without due_date")
    return Task(
        text=text,
        todo_entity=todo_entity,
        due_date=None if due_date is None else date.fromisoformat(due_date),
        due_time=None if due_time is None else time.fromisoformat(due_time),
    )


def extract(
    transcript: str,
    *,
    provider: Provider,
    model: Model,
    fetch: FetchJson,
    today: date,
    session_id: str,
    todo_lists: Sequence[TodoListConfig],
) -> list[Task]:
    """Ask the LLM for the tasks in `transcript`, as one conversation `session_id`.

    Raises:
        HttpError: the request failed.
        ReplyError: the reply is not valid.
    """
    body = request_body(transcript, model, today, todo_lists)
    reply = fetch(model.chat_completions_url, provider.headers(session_id), body)
    return parse_reply(reply, [todo.entity for todo in todo_lists])
