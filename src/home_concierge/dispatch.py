"""The `dispatch` worker: tasks stream -> Home Assistant todo item and notification."""

import logging
import os
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time
from functools import partial
from pathlib import Path

from home_concierge import database, messages
from home_concierge import home_assistant as ha
from home_concierge.config import Config, RemindersConfig
from home_concierge.json_http import HttpError

_LOG = logging.getLogger(__name__)

GROUP = "dispatch"


@dataclass(frozen=True, slots=True)
class Reminders:
    """Success notifications that add an Apple Reminder when tapped.

    `send` is `(message, shortcut data)` -> sends the notification; raises HttpError.
    """

    config: RemindersConfig
    send: Callable[[str, Mapping[str, str]], None]


def process(
    task_id: int,
    *,
    database_path: Path,
    todo_lists: Mapping[str, ha.TodoList],
    add_item: Callable[[ha.TodoList, str, date | None, time | None], None],
    notify: Callable[[str], None],
    notify_target: str,
    reminders: Reminders | None = None,
) -> None:
    """Add one task to its todo list, notify the result and record both calls.

    The task is `dispatched` when the item is added, else `failed`. A failed notification
    is recorded but does not change the task status. A task that is missing or not
    `pending` (already dispatched) is skipped.

    Args:
        todo_lists: The configured lists by entity ID. A task without a list, or with a
            list that is not configured any more, goes to the first list.
        add_item: `(todo_list, text, due_date, due_time)` -> adds the item; raises
            HttpError on failure.
        notify: Sends a notification text; raises HttpError on failure.
        notify_target: The notify entities, stored with the notify attempt.
        reminders: When the item is added to one of its lists, the notification goes
            through `reminders.send` and runs the Shortcut, in place of `notify`.
    """
    with closing(database.connect(database_path)) as connection:
        record = database.task(connection, task_id)
        if record is None or record["status"] != "pending":
            _LOG.warning("Task %s is missing or dispatched, skipped", task_id)
            return
        text = record["text"]
        todo = todo_lists.get(record["todo_entity"]) or next(iter(todo_lists.values()))
        due_date = None if record["due_date"] is None else date.fromisoformat(record["due_date"])
        due_time = None if record["due_time"] is None else time.fromisoformat(record["due_time"])
        todo_error = _error_of(partial(add_item, todo, text, due_date, due_time))
        when = " ".join(filter(None, [record["due_date"], record["due_time"]]))
        what = f"{text} ({when})" if when else text
        message = f"Could not add: {what}" if todo_error else f"Added to {todo.name}: {what}"
        if todo_error is None and reminders and todo.entity_id in reminders.config.todo_lists:
            at = reminders.config.default_time if due_time is None else due_time
            due = None if due_date is None else datetime.combine(due_date, at)
            shortcut = ha.shortcut_data(reminders.config.shortcut, text, due)
            send = partial(reminders.send, message, shortcut)
            target = f"notify.{reminders.config.notify_service}"
        else:
            send, target = partial(notify, message), notify_target
        notify_error = _error_of(send)
        with connection:
            database.insert_dispatch_attempt(
                connection, task_id=task_id, action="todo", target=todo.entity_id, error=todo_error
            )
            database.insert_dispatch_attempt(
                connection,
                task_id=task_id,
                action="notify",
                target=target,
                error=notify_error,
            )
            database.set_task_status(connection, task_id, "failed" if todo_error else "dispatched")
    _LOG.info(
        "Task %s %r: todo %s, notify %s", task_id, text, todo_error or "ok", notify_error or "ok"
    )


def _error_of(call: Callable[[], object]) -> str | None:
    """Run a Home Assistant call; return its error text, or None when it succeeded."""
    try:
        call()
    except HttpError as error:
        _LOG.error("Home Assistant call failed: %s", error)
        return str(error)
    return None


def run(config: Config, env: Mapping[str, str] = os.environ) -> None:
    """Read the todo lists from Home Assistant, then dispatch tasks forever.

    Raises:
        HttpError: Home Assistant or a todo list entity is not available at startup.
    """
    home_assistant = ha.connect(config.home_assistant, env)
    todo_lists = {
        todo.entity: home_assistant.todo_list(todo.entity)
        for todo in config.home_assistant.todo_lists
    }
    for todo in todo_lists.values():
        _LOG.info("Todo list %s: %s", todo.entity_id, todo)
    entities = config.home_assistant.notify_entities
    reminders = config.home_assistant.reminders
    handle = partial(
        process,
        database_path=config.database.path,
        todo_lists=todo_lists,
        add_item=home_assistant.add_todo_item,
        notify=partial(home_assistant.notify, entities),
        notify_target=",".join(entities),
        reminders=None
        if reminders is None
        else Reminders(
            reminders, partial(home_assistant.notify_shortcut, reminders.notify_service)
        ),
    )
    messages.consume(messages.connect(config.redis), messages.TASKS, GROUP, handle)
