"""`status`: check each part of the pipeline and show recent failures.

Each check runs on its own; one failed check does not stop the others.
"""

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import redis

from home_concierge import database, messages
from home_concierge import home_assistant as ha
from home_concierge.config import Config, HomeAssistantConfig, LlmConfig, RedisConfig
from home_concierge.dispatch import GROUP as DISPATCH_GROUP
from home_concierge.extraction.worker import GROUP as EXTRACT_GROUP
from home_concierge.extraction.worker import connect_llm


@dataclass(frozen=True, slots=True)
class Check:
    """Result of one check; `details` are the lines shown under its name."""

    name: str
    ok: bool
    details: list[str]


def checks(config: Config, config_path: Path, env: Mapping[str, str]) -> list[Check]:
    """Run all checks: config, SQLite, Redis, LLM provider and Home Assistant."""
    return [
        _checked("Config", partial(_config, config, config_path)),
        _checked("SQLite", partial(_sqlite, config.database.path)),
        _checked("Redis", partial(_redis, config.redis)),
        _checked("LLM", partial(_llm, config.llm, env)),
        _checked("Home Assistant", partial(_home_assistant, config.home_assistant, env)),
    ]


def report(results: Sequence[Check]) -> str:
    """Text report: `OK` or `FAIL` and the name of each check, then its details."""
    return "\n".join(
        line
        for check in results
        for line in [f"{'OK' if check.ok else 'FAIL':<5} {check.name}"]
        + [f"      {detail}" for detail in check.details]
    )


def _checked(name: str, probe: Callable[[], list[str]]) -> Check:
    """Run `probe`; any exception makes the check fail, with the error as its detail."""
    try:
        return Check(name, True, probe())
    except Exception as error:  # noqa: BLE001  # status reports every kind of failure
        return Check(name, False, [f"{type(error).__name__}: {error}"])


def _config(config: Config, path: Path) -> list[str]:
    return [
        f"file {path.resolve()}",
        f"stt {config.stt.uri}, model {config.stt.model}, language {config.stt.language}",
        f"audio {config.audio.storage_dir}",
    ]


def _sqlite(path: Path) -> list[str]:
    """Schema version, record counts and recent failures; read-only, creates no file."""
    if not path.is_file():
        raise FileNotFoundError(f"{path} does not exist; run `migrate`")
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        pending = database.pending_migrations(connection)
        if pending:
            names = ", ".join(p.name for p in pending)
            raise RuntimeError(f"{path}: migrations not applied: {names}; run `migrate`")
        counts = [
            f"{table}: {_counts(database.status_counts(connection, table))}"
            for table in ("audio_chunks", "transcriptions", "tasks")
        ]
        failures = [
            f"  {row['at']} {row['kind']} {row['id']}: {row['error']}"
            for row in database.recent_failures(connection)
        ]
    return [str(path), *counts, *(["recent failures:", *failures] if failures else [])]


def _counts(by_status: Mapping[str, int]) -> str:
    return ", ".join(f"{count} {status}" for status, count in by_status.items()) or "none"


def _redis(config: RedisConfig) -> list[str]:
    """Stream lengths, and the pending messages of each worker's group."""
    client = messages.connect(config)
    client.ping()
    streams = ((messages.TRANSCRIPTIONS, EXTRACT_GROUP), (messages.TASKS, DISPATCH_GROUP))
    return [f"{config.host}:{config.port}/{config.db}"] + [
        _stream(client, stream, group) for stream, group in streams
    ]


def _stream(client: redis.Redis, stream: messages.Stream, group: str) -> str:
    if not client.exists(stream.name):
        return f"{stream.name}: no messages yet"
    groups = {g["name"]: g for g in client.xinfo_groups(stream.name)}
    pending = groups[group]["pending"] if group in groups else "group not created"
    return f"{stream.name}: {client.xlen(stream.name)} messages, {group} pending: {pending}"


def _llm(config: LlmConfig, env: Mapping[str, str]) -> list[str]:
    _, model, _ = connect_llm(config, env)
    return [f"{config.provider} at {config.base_url}", f"model {model.id}"]


def _home_assistant(config: HomeAssistantConfig, env: Mapping[str, str]) -> list[str]:
    """Token, todo list and notify entities, read from their states."""
    client = ha.connect(config, env)
    todo_lists = [client.todo_list(todo.entity) for todo in config.todo_lists]
    for entity in config.notify_entities:
        client.state(entity)  # HTTP 404 when the entity does not exist
    return [
        config.url,
        *(
            f"todo {t.entity_id} ({t.name}), due date: {t.supports_due_date},"
            f" due time: {t.supports_due_datetime}"
            for t in todo_lists
        ),
        f"notify {', '.join(config.notify_entities)}",
    ]
