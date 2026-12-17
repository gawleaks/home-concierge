import asyncio
import threading
from functools import partial
from pathlib import Path

import pytest
from typer.testing import CliRunner

from home_concierge import dispatch, wyoming_stt
from home_concierge.cli import app
from home_concierge.extraction import worker
from home_concierge.extraction.providers.provider import ProviderError

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"


def test_cli_lists_serve_command() -> None:
    result = CliRunner().invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "serve" in result.output


def test_serve_uses_config_and_option_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    async def fake_run(uri: str, **kwargs: object) -> None:
        calls.append((uri, kwargs))

    monkeypatch.setattr(wyoming_stt, "run", fake_run)
    env = {"OPENCODE_API_KEY": "key", "HOME_ASSISTANT_TOKEN": "token"}
    result = CliRunner().invoke(
        app, ["--config", str(EXAMPLE), "serve", "--model", "base"], env=env
    )

    assert result.exit_code == 0, result.output
    [(uri, kwargs)] = calls
    sink = kwargs.pop("sink")
    assert uri == "tcp://0.0.0.0:10300"
    assert kwargs == {
        "model": "base",
        "language": "pl",
        "device": "cpu",
        "compute_type": "int8",
        "beam_size": 5,
    }
    assert isinstance(sink, partial)
    assert sink.keywords["model"] == "base"


def test_serve_reports_config_error(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["--config", str(tmp_path / "nope.toml"), "serve"])

    assert result.exit_code == 1
    assert "Config error: config file not found" in result.output


def test_migrate_applies_once(tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    db_path = tmp_path / "data" / "home.db"
    config_file.write_text(EXAMPLE.read_text().replace("data/home-concierge.db", str(db_path)))
    env = {"OPENCODE_API_KEY": "key", "HOME_ASSISTANT_TOKEN": "token"}
    args = ["--config", str(config_file), "migrate"]

    first = CliRunner().invoke(app, args, env=env)
    second = CliRunner().invoke(app, args, env=env)

    assert first.exit_code == 0, first.output
    assert "Applied 001_initial.sql" in first.output
    assert "is up to date" in second.output


def test_extract_reports_provider_error(tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        EXAMPLE.read_text()
        .replace('provider = "opencode"', 'provider = "llamacpp"')
        .replace("https://opencode.ai/inference/go/v1", "http://127.0.0.1:9/v1")
    )
    env = {"OPENCODE_API_KEY": "key", "HOME_ASSISTANT_TOKEN": "token"}

    result = CliRunner().invoke(app, ["--config", str(config_file), "extract"], env=env)

    assert result.exit_code == 1
    assert "LLM provider error: cannot list models" in result.output


def test_dispatch_reports_home_assistant_error(tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        EXAMPLE.read_text().replace("http://homeassistant.local:8123", "http://127.0.0.1:9")
    )
    env = {"OPENCODE_API_KEY": "key", "HOME_ASSISTANT_TOKEN": "token"}

    result = CliRunner().invoke(app, ["--config", str(config_file), "dispatch"], env=env)

    assert result.exit_code == 1
    assert "Home Assistant error: http://127.0.0.1:9/api/states/todo.powiadomienia" in result.output


def test_run_stops_when_a_worker_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def serve_forever(uri: str, **kwargs: object) -> None:
        await asyncio.Event().wait()

    def failing_extract(config: object, env: object) -> None:
        raise ProviderError("model 'x' is not available")

    monkeypatch.setattr(wyoming_stt, "run", serve_forever)
    monkeypatch.setattr(worker, "run", failing_extract)
    monkeypatch.setattr(dispatch, "run", lambda config, env: threading.Event().wait())
    env = {"OPENCODE_API_KEY": "key", "HOME_ASSISTANT_TOKEN": "token"}

    result = CliRunner().invoke(app, ["--config", str(EXAMPLE), "run"], env=env)

    assert result.exit_code == 1
    assert "Startup error: model 'x' is not available" in result.output
