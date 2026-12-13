"""The `extract` worker: transcriptions stream -> LLM -> tasks records and tasks stream."""

import logging
import os
import uuid
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import date
from functools import partial
from pathlib import Path

from home_concierge import database, messages
from home_concierge import home_assistant as ha
from home_concierge.config import Config, LlmConfig
from home_concierge.extraction import tasks
from home_concierge.extraction.providers import PROVIDERS
from home_concierge.extraction.providers.provider import Model, Provider, select_model
from home_concierge.json_http import FetchJson, HttpError, request_json

_LOG = logging.getLogger(__name__)

GROUP = "extract"


def process(
    transcription_id: int,
    *,
    database_path: Path,
    extract: Callable[[str], list[tasks.Task]],
    publish: Callable[[int], None],
    notify: Callable[[str], None],
) -> None:
    """Extract the tasks of one transcription, store them and publish their IDs.

    A transcription that is missing or already processed is skipped. No tasks and a
    failed extraction are recorded in the transcription status and notified.

    Args:
        extract: Transcript text -> tasks; raises HttpError or ReplyError on failure.
        publish: Sends a task ID to the `tasks` stream.
        notify: Sends a notification text to Home Assistant.
    """
    with closing(database.connect(database_path)) as connection:
        record = database.transcription(connection, transcription_id)
        if record is None or record["status"] != "transcribed":
            _LOG.warning("Transcription %s is missing or processed, skipped", transcription_id)
            return
        text = record["text"]
        try:
            found = extract(text)
        except (HttpError, tasks.ReplyError) as error:
            _LOG.error("Extraction failed for %r: %s", text, error)
            with connection:
                database.set_transcription_status(
                    connection, transcription_id, "failed", str(error)
                )
            notify(f"Could not process: {text}")
            return
        if not found:
            with connection:
                database.set_transcription_status(connection, transcription_id, "no_tasks")
            notify(f"No task found in: {text}")
            return
        with connection:
            task_ids = [
                database.insert_task(
                    connection,
                    transcription_id=transcription_id,
                    text=task.text,
                    todo_entity=task.todo_entity,
                    due_date=task.due_date,
                    due_time=task.due_time,
                )
                for task in found
            ]
            database.set_transcription_status(connection, transcription_id, "extracted")
    _LOG.info("Transcription %s: %d tasks %s", transcription_id, len(found), found)
    for task_id in task_ids:
        publish(task_id)


def notify_logging_errors(send: Callable[[str], None], message: str) -> None:
    """Send a notification with `send`; a failure is only logged, it changes no status."""
    try:
        send(message)
    except HttpError:
        _LOG.exception("Notification failed: %r", message)


def connect_llm(llm: LlmConfig, env: Mapping[str, str]) -> tuple[Provider, Model, FetchJson]:
    """The configured provider, the selected model and the fetch function with the timeout.

    Raises:
        ProviderError: the provider has no usable models, or not the configured one.
    """
    fetch = partial(request_json, timeout=llm.timeout_s)
    api_key = None if llm.api_key_env is None else env[llm.api_key_env]
    provider = PROVIDERS[llm.provider](base_url=llm.base_url, api_key=api_key, fetch=fetch)
    return provider, select_model(provider.models(), llm.model), fetch


def run(config: Config, env: Mapping[str, str] = os.environ) -> None:
    """Connect the provider, Home Assistant and Redis, then process transcriptions forever.

    Raises:
        ProviderError: the provider has no usable models, or not the configured one.
    """
    provider, model, fetch_llm = connect_llm(config.llm, env)
    _LOG.info("LLM provider %s, model %s", config.llm.provider, model.id)

    home_assistant = ha.connect(config.home_assistant, env)
    client = messages.connect(config.redis)
    handle = partial(
        process,
        database_path=config.database.path,
        extract=lambda text: tasks.extract(
            text,
            provider=provider,
            model=model,
            fetch=fetch_llm,
            today=date.today(),
            session_id=str(uuid.uuid4()),  # one transcription is one conversation
            todo_lists=config.home_assistant.todo_lists,
        ),
        publish=partial(messages.publish, client, messages.TASKS),
        notify=partial(
            notify_logging_errors,
            partial(home_assistant.notify, config.home_assistant.notify_entities),
        ),
    )
    messages.consume(client, messages.TRANSCRIPTIONS, GROUP, handle)
