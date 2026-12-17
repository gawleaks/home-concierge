"""Application configuration: one TOML file for each environment.

Secrets are not in the file. The file gives the names of the environment variables
that hold them (`*_env` keys). `load` checks that these variables are set, but the
config keeps only the names, so a logged config never shows a secret.
"""

import os
import tomllib
from collections.abc import Mapping
from dataclasses import MISSING, dataclass, field, fields, is_dataclass
from datetime import time
from pathlib import Path
from types import UnionType
from typing import Literal, get_args, get_origin, get_type_hints

DEFAULT_PATH = Path("config.toml")
PATH_ENV_VAR = "HOME_CONCIERGE_CONFIG"


class ConfigError(Exception):
    """The config file is missing or not valid, or a secret variable is not set."""


@dataclass(frozen=True, slots=True)
class RedisConfig:
    """Redis server for the streams between the workers."""

    host: str = "localhost"
    port: int = 6379
    db: int = 0


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    """SQLite database file."""

    path: Path


@dataclass(frozen=True, slots=True)
class AudioRetention:
    """Limits for stored audio files; the oldest files are removed first."""

    max_files: int = 500
    max_total_mb: int = 2048


@dataclass(frozen=True, slots=True)
class AudioConfig:
    """Where the audio of each voice command is stored."""

    storage_dir: Path
    retention: AudioRetention = AudioRetention()


@dataclass(frozen=True, slots=True, kw_only=True)
class SttConfig:
    """Wyoming speech-to-text server (`serve`)."""

    uri: str = "tcp://0.0.0.0:10300"
    model: str = "small"
    language: str = "pl"
    device: str = "cpu"
    compute_type: str = "int8"
    beam_size: int = 5


@dataclass(frozen=True, slots=True, kw_only=True)
class LlmConfig:
    """LLM provider for task extraction.

    `model` is optional: without it, the provider's first model is used.
    `api_key_env` names the variable with the API key; omit it for llamacpp.
    """

    provider: Literal["opencode", "llamacpp"]
    base_url: str
    model: str | None = None
    api_key_env: str | None = None
    timeout_s: float = 30.0


@dataclass(frozen=True, slots=True, kw_only=True)
class TodoListConfig:
    """A todo list that tasks can go to. The LLM chooses the list by its description."""

    entity: str
    description: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RemindersConfig:
    """Apple Reminders through an iOS Shortcut that runs when the notification is tapped.

    For a task added to one of `todo_lists`, the success notification goes to the Companion
    app action `notify.<notify_service>` with the Shortcut `shortcut`. A task with a date
    and no time gets an alert at `default_time`.
    """

    notify_service: str
    todo_lists: tuple[str, ...]
    shortcut: str = "Dodaj przypomnienie"
    default_time: time = time(7, 0)


@dataclass(frozen=True, slots=True, kw_only=True)
class HomeAssistantConfig:
    """Home Assistant REST API, todo lists and notification targets.

    `token_env` names the variable with the long-lived access token. The first todo list
    is the default for tasks stored without a list. Without `reminders`, no Shortcut runs.
    """

    url: str
    token_env: str
    todo_lists: tuple[TodoListConfig, ...]
    notify_entities: tuple[str, ...]
    reminders: RemindersConfig | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Config:
    """The whole config file. Sections that have only defaults can be omitted."""

    database: DatabaseConfig
    audio: AudioConfig
    llm: LlmConfig
    home_assistant: HomeAssistantConfig
    redis: RedisConfig = field(default_factory=RedisConfig)
    stt: SttConfig = field(default_factory=SttConfig)


def load(path: Path, env: Mapping[str, str] = os.environ) -> Config:
    """Read and validate the config file, and check that its secret variables are set.

    Raises:
        ConfigError: with a message that names the file, key or variable.
    """
    try:
        data = tomllib.loads(path.read_text())
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path}: {error}") from None

    config = _build(Config, data, "")
    entities = [todo.entity for todo in config.home_assistant.todo_lists]
    if not entities or len(set(entities)) != len(entities):
        raise ConfigError("[home_assistant] todo_lists: give one or more lists, each entity once")
    reminders = config.home_assistant.reminders
    if reminders is not None and not set(reminders.todo_lists) <= set(entities):
        raise ConfigError("[home_assistant.reminders] todo_lists: use lists from todo_lists")
    secret_names = (config.home_assistant.token_env, config.llm.api_key_env)
    missing = [name for name in secret_names if name is not None and not env.get(name)]
    if missing:
        raise ConfigError(f"environment variables not set: {', '.join(missing)}")
    return config


def _build[T](cls: type[T], data: Mapping[str, object], where: str) -> T:
    """Make dataclass `cls` from a TOML table; reject unknown and missing keys."""
    cls_fields = fields(cls)  # pyright: ignore[reportArgumentType]  # only dataclasses come here
    names = {f.name for f in cls_fields}
    required = {f.name for f in cls_fields if f.default is MISSING and f.default_factory is MISSING}
    if unknown := sorted(data.keys() - names):
        raise ConfigError(f"[{where or 'top level'}] unknown keys: {', '.join(unknown)}")
    if missing := sorted(required - data.keys()):
        raise ConfigError(f"[{where or 'top level'}] missing keys: {', '.join(missing)}")

    hints = get_type_hints(cls)
    return cls(
        **{
            name: _convert(hints[name], value, f"{where}.{name}".lstrip("."))
            for name, value in data.items()
        }
    )


def _convert(hint: object, value: object, where: str) -> object:
    """Check a TOML value against a field type and convert it (Path, tuple, nested table)."""
    origin, args = get_origin(hint), get_args(hint)
    if isinstance(hint, type) and is_dataclass(hint):
        if not isinstance(value, dict):
            raise ConfigError(f"{where}: expected a table")
        return _build(hint, value, where)
    if origin is Literal:
        if value not in args:
            raise ConfigError(f"{where}: must be one of {', '.join(map(repr, args))}")
        return value
    if origin is UnionType:  # X | None: TOML has no null, so the value is an X
        (inner,) = (arg for arg in args if arg is not type(None))
        return _convert(inner, value, where)
    if origin is tuple:
        if not isinstance(value, list):
            raise ConfigError(f"{where}: expected a list")
        return tuple(_convert(args[0], item, f"{where}[{i}]") for i, item in enumerate(value))
    if hint is Path:
        return Path(str(_convert(str, value, where)))
    if hint is float and type(value) is int:
        return float(value)
    if type(value) is not hint:  # `type`, not isinstance: a bool is not an int here
        expected = getattr(hint, "__name__", str(hint))
        raise ConfigError(f"{where}: expected {expected}, got {type(value).__name__}")
    return value
