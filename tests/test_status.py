from contextlib import closing
from pathlib import Path

import fakeredis
import pytest

from home_concierge import config, database, messages, status

ENV = {"OPENCODE_API_KEY": "key", "HOME_ASSISTANT_TOKEN": "token"}
EXAMPLE = Path(__file__).parent.parent / "config.example.toml"


def _config(tmp_path: Path) -> config.Config:
    path = tmp_path / "config.toml"
    path.write_text(
        EXAMPLE.read_text()
        .replace("data/home-concierge.db", str(tmp_path / "home.db"))
        .replace("https://opencode.ai/inference/go/v1", "http://127.0.0.1:9/v1")
        .replace("http://homeassistant.local:8123", "http://127.0.0.1:9")
    )
    return config.load(path, ENV)


def test_status_reports_each_part(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(messages, "connect", lambda config: client)
    messages.publish(client, messages.TRANSCRIPTIONS, 1)
    loaded = _config(tmp_path)
    with closing(database.connect(loaded.database.path)) as connection, connection:
        database.migrate(connection)
        database.insert_audio_chunk(
            connection,
            source="wyoming",
            file_path=tmp_path / "a.wav",
            duration_ms=500,
            sample_rate=16000,
            status="failed",
            error="RuntimeError('model crashed')",
        )

    results = {check.name: check for check in status.checks(loaded, Path("config.toml"), ENV)}
    text = status.report(list(results.values()))

    assert [results[name].ok for name in ("Config", "SQLite", "Redis")] == [True] * 3
    assert not results["LLM"].ok
    assert not results["Home Assistant"].ok
    assert "audio_chunks: 1 failed" in text
    assert "audio 1: RuntimeError('model crashed')" in text
    assert "transcriptions: 1 messages, extract pending: group not created" in text
    assert "tasks: no messages yet" in text
    assert "FAIL  LLM" in text


def test_status_fails_without_database(tmp_path: Path) -> None:
    [check] = [c for c in status.checks(_config(tmp_path), Path("c"), ENV) if c.name == "SQLite"]

    assert not check.ok
    assert not (tmp_path / "home.db").exists()  # status creates no file
