"""SQLite database: connection settings, SQL migrations and pipeline records.

Migrations are the numbered `.sql` files in `home_concierge/migrations/`. Each file is
applied once, in name order, and recorded in `schema_migrations`.
"""

import sqlite3
from collections.abc import Iterable
from datetime import date, time
from pathlib import Path
from typing import Literal

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(path: Path) -> sqlite3.Connection:
    """Open the database, with foreign keys on and WAL mode for several processes.

    The parent directory is created when it does not exist.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def migrate(connection: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply the migrations that are not recorded yet; return their file names.

    Each migration and its record are one transaction: a failed migration changes nothing.
    """
    connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations"
        " (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL) STRICT"
    )
    connection.commit()
    pending = pending_migrations(connection, directory)
    for path in pending:
        _apply(connection, path)
    return [path.name for path in pending]


def pending_migrations(
    connection: sqlite3.Connection, directory: Path = MIGRATIONS_DIR
) -> list[Path]:
    """Migration files not applied yet, in name order (all of them in a new database)."""
    has_table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    rows = connection.execute("SELECT version FROM schema_migrations") if has_table else []
    applied = {row[0] for row in rows}
    return sorted(path for path in directory.glob("*.sql") if path.name not in applied)


def _apply(connection: sqlite3.Connection, path: Path) -> None:
    """Run one migration file and record it, in one transaction."""
    record = (
        "INSERT INTO schema_migrations (version, applied_at)"
        f" VALUES ('{path.name}', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));"
    )
    try:
        connection.executescript(f"BEGIN;\n{path.read_text()}\n{record}\nCOMMIT;")
    except sqlite3.Error:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise


def insert_audio_chunk(
    connection: sqlite3.Connection,
    *,
    source: str,
    file_path: Path,
    duration_ms: int,
    sample_rate: int,
    status: Literal["received", "transcribed", "failed"],
    error: str | None = None,
) -> int:
    """Add the record of one voice command's audio; return its ID."""
    return connection.execute(
        "INSERT INTO audio_chunks (source, file_path, duration_ms, sample_rate, status, error)"
        " VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
        (source, str(file_path), duration_ms, sample_rate, status, error),
    ).fetchone()[0]


def insert_transcription(
    connection: sqlite3.Connection,
    *,
    audio_chunk_id: int,
    provider: str,
    model: str,
    language: str,
    text: str,
) -> int:
    """Add a transcription with status `transcribed`; return its ID."""
    return connection.execute(
        "INSERT INTO transcriptions (audio_chunk_id, provider, model, language, text)"
        " VALUES (?, ?, ?, ?, ?) RETURNING id",
        (audio_chunk_id, provider, model, language, text),
    ).fetchone()[0]


def mark_pruned(connection: sqlite3.Connection, file_paths: Iterable[Path]) -> None:
    """Mark the audio records of deleted files as `pruned`; the records stay."""
    connection.executemany(
        "UPDATE audio_chunks SET status = 'pruned' WHERE file_path = ?",
        ((str(path),) for path in file_paths),
    )


def transcription(connection: sqlite3.Connection, transcription_id: int) -> sqlite3.Row | None:
    """The transcription record (`text`, `status`, ...), or None when there is none."""
    return connection.execute(
        "SELECT * FROM transcriptions WHERE id = ?", (transcription_id,)
    ).fetchone()


def set_transcription_status(
    connection: sqlite3.Connection,
    transcription_id: int,
    status: Literal["extracted", "no_tasks", "failed"],
    error: str | None = None,
) -> None:
    """Record the result of the task extraction."""
    connection.execute(
        "UPDATE transcriptions SET status = ?, error = ? WHERE id = ?",
        (status, error, transcription_id),
    )


def insert_task(
    connection: sqlite3.Connection,
    *,
    transcription_id: int,
    text: str,
    todo_entity: str,
    due_date: date | None,
    due_time: time | None = None,
) -> int:
    """Add a task with status `pending`; return its ID."""
    return connection.execute(
        "INSERT INTO tasks (transcription_id, text, todo_entity, due_date, due_time)"
        " VALUES (?, ?, ?, ?, ?) RETURNING id",
        (
            transcription_id,
            text,
            todo_entity,
            None if due_date is None else due_date.isoformat(),
            None if due_time is None else f"{due_time:%H:%M}",
        ),
    ).fetchone()[0]


def task(connection: sqlite3.Connection, task_id: int) -> sqlite3.Row | None:
    """The task record (`text`, `due_date`, `status`, ...), or None when there is none."""
    return connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()


def set_task_status(
    connection: sqlite3.Connection, task_id: int, status: Literal["dispatched", "failed"]
) -> None:
    """Record the result of the dispatch."""
    connection.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))


def insert_dispatch_attempt(
    connection: sqlite3.Connection,
    *,
    task_id: int,
    action: Literal["todo", "notify"],
    target: str,
    error: str | None,
) -> None:
    """Record one Home Assistant call for a task; `error` None means it succeeded."""
    connection.execute(
        "INSERT INTO dispatch_attempts (task_id, action, target, status, error)"
        " VALUES (?, ?, ?, ?, ?)",
        (task_id, action, target, "succeeded" if error is None else "failed", error),
    )


def status_counts(
    connection: sqlite3.Connection, table: Literal["audio_chunks", "transcriptions", "tasks"]
) -> dict[str, int]:
    """Number of records for each status, e.g. `{"dispatched": 12, "failed": 1}`."""
    rows = connection.execute(f"SELECT status, count(*) FROM {table} GROUP BY status ORDER BY 1")
    return {status: count for status, count in rows}


def recent_failures(connection: sqlite3.Connection, limit: int = 5) -> list[sqlite3.Row]:
    """The newest failures of all steps: `at`, `kind`, `id` and `error`, newest first."""
    return connection.execute(
        """
        SELECT received_at AS at, 'audio' AS kind, id, error
          FROM audio_chunks WHERE status = 'failed'
        UNION ALL
        SELECT created_at, 'transcription', id, error
          FROM transcriptions WHERE status = 'failed'
        UNION ALL
        SELECT created_at, 'task ' || action, task_id, error
          FROM dispatch_attempts WHERE status = 'failed'
        ORDER BY at DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()
