import sqlite3
from pathlib import Path

import pytest

from home_concierge import database


def _tables(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {row[0] for row in rows}


def test_migrate_creates_tables_once(tmp_path: Path) -> None:
    connection = database.connect(tmp_path / "data" / "home.db")

    assert database.migrate(connection) == ["001_initial.sql", "002_task_list_and_time.sql"]
    assert database.migrate(connection) == []
    assert {
        "schema_migrations",
        "audio_chunks",
        "transcriptions",
        "tasks",
        "dispatch_attempts",
    } <= _tables(connection)


def test_schema_rejects_bad_status_and_missing_parent(tmp_path: Path) -> None:
    connection = database.connect(tmp_path / "home.db")
    database.migrate(connection)

    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        connection.execute(
            "INSERT INTO audio_chunks (source, file_path, duration_ms, sample_rate, status)"
            " VALUES ('wyoming', 'a.wav', 500, 16000, 'lost')"
        )
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        connection.execute("INSERT INTO tasks (transcription_id, text) VALUES (42, 'kup mleko')")


def test_failed_migration_changes_nothing(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_ok.sql").write_text("CREATE TABLE a (id INTEGER PRIMARY KEY);")
    (migrations / "002_bad.sql").write_text("CREATE TABLE b (id INTEGER);\nNOT SQL;")
    connection = database.connect(tmp_path / "home.db")

    with pytest.raises(sqlite3.OperationalError):
        database.migrate(connection, migrations)

    assert "a" in _tables(connection)
    assert "b" not in _tables(connection)
    versions = [row[0] for row in connection.execute("SELECT version FROM schema_migrations")]
    assert versions == ["001_ok.sql"]
