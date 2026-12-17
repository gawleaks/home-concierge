from collections.abc import Callable
from datetime import time
from pathlib import Path

import pytest

from home_concierge import config

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"
SECRETS = {"OPENCODE_API_KEY": "key", "HOME_ASSISTANT_TOKEN": "token"}

MINIMAL = """
[database]
path = "x.db"
[audio]
storage_dir = "audio"
[llm]
provider = "llamacpp"
base_url = "http://localhost:8080/v1"
[home_assistant]
url = "http://ha:8123"
token_env = "HOME_ASSISTANT_TOKEN"
notify_entities = ["notify.phone"]
[[home_assistant.todo_lists]]
entity = "todo.list"
description = "everything"
"""


def _load_text(tmp_path: Path, text: str, env: dict[str, str] = SECRETS) -> config.Config:
    path = tmp_path / "config.toml"
    path.write_text(text)
    return config.load(path, env)


def test_example_config_is_valid() -> None:
    loaded = config.load(EXAMPLE, SECRETS)

    assert loaded.llm.provider == "llamacpp"
    assert loaded.llm.api_key_env is None
    assert loaded.llm.timeout_s == 30.0
    assert loaded.database.path == Path("data/home-concierge.db")
    assert loaded.home_assistant.notify_entities == ("notify.my_iphone",)
    assert [t.entity for t in loaded.home_assistant.todo_lists] == [
        "todo.powiadomienia",
        "todo.shopping_list",
    ]
    assert loaded.home_assistant.reminders == config.RemindersConfig(
        notify_service="mobile_app_my_iphone",
        todo_lists=("todo.powiadomienia",),
        shortcut="Dodaj przypomnienie",
        default_time=time(7, 0),
    )


def test_defaults_fill_omitted_sections_and_keys(tmp_path: Path) -> None:
    loaded = _load_text(tmp_path, MINIMAL)

    assert loaded.stt == config.SttConfig()
    assert loaded.redis == config.RedisConfig()
    assert loaded.audio.retention == config.AudioRetention()
    assert loaded.llm.model is None
    assert loaded.home_assistant.reminders is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda t: t + "[stt]\nmodle = 'x'\n", "[stt] unknown keys: modle"),
        (lambda t: t.replace('description = "everything"\n', ""), "missing keys: description"),
        (lambda t: t.replace("[[home_assistant.todo_lists]]", "[x]"), "unknown keys: x"),
        (lambda t: t + t[t.index("[[home") :], "each entity once"),
        (lambda t: t.replace('"llamacpp"', '"ollama"'), "llm.provider: must be one of"),
        (lambda t: t + "[redis]\nport = '6379'\n", "redis.port: expected int, got str"),
        (lambda t: t + "[stt]\nbeam_size = true\n", "stt.beam_size: expected int, got bool"),
        (lambda t: t.replace('["notify.phone"]', "[1]"), "notify_entities[0]: expected str"),
        (
            lambda t: "audio = 1\n" + t.replace('[audio]\nstorage_dir = "audio"\n', ""),
            "audio: expected a table",
        ),
        (
            lambda t: (
                t + "[home_assistant.reminders]\nnotify_service = 'x'\ntodo_lists = ['todo.x']\n"
            ),
            "use lists from todo_lists",
        ),
        (lambda t: "x = 1\n" + t, "[top level] unknown keys: x"),
        (lambda t: t + "[", "config.toml:"),
    ],
)
def test_invalid_config_is_rejected(
    tmp_path: Path, change: Callable[[str], str], message: str
) -> None:
    with pytest.raises(config.ConfigError) as error:
        _load_text(tmp_path, change(MINIMAL))

    assert message in str(error.value)


def test_missing_secret_variable_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(config.ConfigError) as error:
        _load_text(tmp_path, MINIMAL, env={})

    assert "HOME_ASSISTANT_TOKEN" in str(error.value)


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(config.ConfigError, match="config file not found"):
        config.load(tmp_path / "nope.toml", SECRETS)
