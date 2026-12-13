# Python Port Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Establish the root-level Python 3.12 Home Concierge package with uv tooling, TOML configuration, SQLite migrations/repository, Redis message contracts, and `migrate`/`status` CLI commands.

**Architecture:** The new package lives at the repository root in a standard `src/` layout. Configuration is parsed once and resolves secrets from named environment variables. SQLite is accessed through focused database modules; SQL migrations are applied in version order. Redis stream messages are typed/serialized in one module, but workers are deferred to later plans.

**Tech Stack:** Python 3.12, uv, Typer, pytest, ruff, pyrefly, sqlite3, redis-py, TOML via `tomllib`.

## Global Constraints

- Python version is exactly 3.12 for development and deployment.
- Project manager is uv; dependencies and commands are declared in `pyproject.toml`.
- Use ruff for formatting/linting, pyrefly for type checking, and pytest for tests.
- Prefer functional Python style where practical.
- New Python imports use `home_concierge`; distribution and CLI are `home-concierge`.
- TOML is the config format; secrets must be resolved from environment variables, never stored in TOML.
- Runtime logs go to stdout/stderr; do not log secret values.
- Do not push Git commits. Commit messages follow Conventional Commits.
- Redis stream defaults are `transcriptions` and `tasks`. There is no audio stream: `serve` transcribes in the Home Assistant request (see the spec).
- Use stdlib `sqlite3`; do not add an ORM or a migration framework.

---

## Target file structure

```text
home-concierge/
  AGENTS.md
  pyproject.toml
  uv.lock
  README.md
  config.example.toml
  src/home_concierge/
    __init__.py
    __main__.py
    cli.py
    config.py
    status.py
    db/
      __init__.py
      connection.py
      migrations.py
      repository.py
    queue/
      __init__.py
      messages.py
      redis_streams.py
  migrations/
    001_initial.sql
  tests/
    conftest.py
    test_cli.py
    test_config.py
    test_migrations.py
    test_repository.py
    test_queue_messages.py
  docs/superpowers/specs/2026-07-07-python-port-design.md
  docs/superpowers/plans/2026-07-07-python-port-foundation.md
  legacy/home-concierge-clj/
```

## Task 1: Make the root directory the Git worktree and archive the Clojure checkout

**Files:**
- Move: `home-concierge-clj/.git` → `.git`
- Move: all remaining `home-concierge-clj/` contents → `legacy/home-concierge-clj/`
- Keep: `AGENTS.md`, `docs/` at repository root

**Consumes:** Existing nested Git repository at `home-concierge-clj/.git`.

**Produces:** Root-level Git worktree; old Clojure project preserved below `legacy/home-concierge-clj/`.

- [ ] **Step 1: Confirm no root Git metadata exists and inspect the nested checkout**

Run:

```bash
[ ! -e .git ] && test -d home-concierge-clj/.git
git -C home-concierge-clj status --short
```

Expected: the first command exits 0; the second shows the current Clojure checkout state.

- [ ] **Step 2: Move the Git metadata to the root and archive the old checkout**

Run:

```bash
mv home-concierge-clj/.git .git
mkdir -p legacy/home-concierge-clj
shopt -s dotglob nullglob
mv home-concierge-clj/* legacy/home-concierge-clj/
rmdir home-concierge-clj
```

The root `docs/` directory remains the canonical location for the approved spec and plans. The archived Clojure tree retains its old documentation and editor files but no nested `.git` directory.

- [ ] **Step 3: Verify Git recognizes the root worktree and the legacy move**

Run:

```bash
git rev-parse --show-toplevel
git status --short
git diff --summary --find-renames
```

Expected: `git rev-parse --show-toplevel` prints the `home-concierge` root. The summary shows old Clojure paths moved under `legacy/home-concierge-clj/`, plus root documentation.

- [ ] **Step 4: Commit the repository-root transition**

Run:

```bash
git add -A
git commit -m "chore: move clojure project to legacy"
```

Expected: one local commit; do not push.

## Task 2: Create the uv package and quality-tool baseline

**Files:**
- Create: `pyproject.toml`
- Create: `src/home_concierge/__init__.py`
- Create: `src/home_concierge/__main__.py`
- Create: `tests/conftest.py`
- Create: `tests/test_cli.py`
- Create: `README.md`

**Consumes:** Root-level repository from Task 1.

**Produces:** Installable `home-concierge` command, with a testable CLI entry point.

- [ ] **Step 1: Write a failing CLI smoke test**

Create `tests/test_cli.py`:

```python
from typer.testing import CliRunner

from home_concierge.cli import app


def test_cli_shows_commands() -> None:
    result = CliRunner().invoke(app, ["--help"])

    assert result.exit_code == 0
    assert "migrate" in result.output
    assert "status" in result.output
```

- [ ] **Step 2: Create project metadata and install dependencies**

Create `pyproject.toml`:

```toml
[project]
name = "home-concierge"
version = "0.1.0"
description = "Home Assistant voice tasks pipeline"
readme = "README.md"
requires-python = ">=3.12,<3.13"
dependencies = [
  "redis>=5.0",
  "typer>=0.12",
]

[project.scripts]
home-concierge = "home_concierge.cli:app"

[dependency-groups]
dev = [
  "pyrefly>=0.20",
  "pytest>=8.0",
  "ruff>=0.6",
]

[build-system]
requires = ["hatchling>=1.25"]
build-backend = "hatchling.build"

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.pytest.ini_options]
testpaths = ["tests"]

[tool.pyrefly]
project-includes = ["src", "tests"]
```

Create empty `src/home_concierge/__init__.py` and `tests/conftest.py`. Create `README.md` containing at least:

```markdown
# Home Concierge

A Python pipeline that is a Wyoming STT server for Home Assistant voice commands, extracts tasks from the transcripts, and dispatches them.

## Development

```bash
uv sync
uv run pytest
uv run ruff format .
uv run ruff check .
uv run pyrefly check
```
```

Run:

```bash
uv sync
```

Expected: uv writes `uv.lock` and creates/updates `.venv`.

- [ ] **Step 3: Implement the minimum CLI**

Create `src/home_concierge/cli.py`:

```python
import typer

app = typer.Typer(no_args_is_help=True)


@app.command()
def migrate() -> None:
    """Apply database migrations."""
    raise typer.Exit("Migration support is not installed yet.")


@app.command()
def status() -> None:
    """Show runtime dependency status."""
    raise typer.Exit("Status support is not installed yet.")
```

Create `src/home_concierge/__main__.py`:

```python
from home_concierge.cli import app

app()
```

- [ ] **Step 4: Run the smoke test and quality checks**

Run:

```bash
uv run pytest tests/test_cli.py -v
uv run ruff format .
uv run ruff check .
uv run pyrefly check
```

Expected: test passes; ruff reports no violations; pyrefly reports no type errors.

- [ ] **Step 5: Commit the package baseline**

Run:

```bash
git add pyproject.toml uv.lock README.md src/home_concierge tests
git commit -m "feat: add python package baseline"
```

## Task 3: Add TOML configuration and environment-secret resolution

**Files:**
- Create: `src/home_concierge/config.py`
- Create: `config.example.toml`
- Create: `tests/test_config.py`
- Modify: `src/home_concierge/cli.py`

**Consumes:** Typer app from Task 2.

**Produces:** `load_config(path: Path) -> AppConfig`, `config_path(argument: Path | None) -> Path`, and typed configuration required by later workers.

- [ ] **Step 1: Write failing configuration tests**

Create `tests/test_config.py`:

```python
from pathlib import Path

import pytest

from home_concierge.config import load_config


def test_load_config_resolves_named_secret(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text(
        """[redis]\nhost = \"localhost\"\nport = 6379\n
[database]\npath = \"/tmp/home.db\"\n
[audio]\nstorage_dir = \"/tmp/audio\"\n
[audio.retention]\nmax_files = 2\nmax_total_mb = 1\n
[transcription]\nprovider = \"faster_whisper\"\nmodel = \"tiny\"\ndevice = \"cpu\"\ncompute_type = \"int8\"\n
[extraction]\nprovider = \"ollama\"\nmodel = \"gemma3:4b\"\nurl = \"http://ollama\"\n
[adapters.shopping]\ntype = \"home_assistant\"\nenabled = true\nurl = \"http://ha\"\ntoken_env = \"HOME_ASSISTANT_TOKEN\"\ntodo_list = \"shopping\"\n"""
    )
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", "secret")

    config = load_config(config_file)

    assert config.adapters["shopping"].token == "secret"


def test_load_config_rejects_missing_secret(tmp_path: Path) -> None:
    config_file = tmp_path / "config.toml"
    config_file.write_text('[redis]\nhost = "localhost"\nport = 6379\n')

    with pytest.raises(ValueError, match="database"):
        load_config(config_file)
```

- [ ] **Step 2: Run tests to verify failure**

Run:

```bash
uv run pytest tests/test_config.py -v
```

Expected: FAIL because `home_concierge.config` does not exist.

- [ ] **Step 3: Implement immutable config models and loader**

Create `src/home_concierge/config.py` with frozen dataclasses for `RedisConfig`, `DatabaseConfig`, `AudioRetentionConfig`, `AudioConfig`, `TranscriptionConfig`, `ExtractionConfig`, `AdapterConfig`, and `AppConfig`. Use `tomllib.loads(path.read_text())`; validate required sections with direct key access; resolve `token_env` through `os.environ`; raise `ValueError` naming the missing setting or environment variable. The public interface is:

```python
def load_config(path: Path) -> AppConfig: ...


def default_config_path(argument: Path | None) -> Path: ...
```

`default_config_path` returns `argument`, otherwise `Path(os.environ.get("HOME_CONCIERGE_CONFIG", "config.toml"))`.

Create `config.example.toml` using the approved spec’s TOML example, but set `token_env = "HOME_ASSISTANT_TOKEN"` and never include a token value.

Add a root callback to `src/home_concierge/cli.py` that accepts `--config`, calls `default_config_path`, and stores the `Path` in `context.obj["config_path"]`. Do not load the configuration for `--help`.

- [ ] **Step 4: Run configuration tests and checks**

Run:

```bash
uv run pytest tests/test_config.py -v
uv run ruff format src/home_concierge/config.py src/home_concierge/cli.py tests/test_config.py
uv run ruff check .
uv run pyrefly check
```

Expected: all tests/checks pass.

- [ ] **Step 5: Commit configuration support**

Run:

```bash
git add config.example.toml src/home_concierge/config.py src/home_concierge/cli.py tests/test_config.py
git commit -m "feat: add toml configuration"
```

## Task 4: Add SQL migrations and SQLite connection support

**Files:**
- Create: `migrations/001_initial.sql`
- Create: `src/home_concierge/db/__init__.py`
- Create: `src/home_concierge/db/connection.py`
- Create: `src/home_concierge/db/migrations.py`
- Create: `tests/test_migrations.py`
- Modify: `src/home_concierge/cli.py`

**Consumes:** `DatabaseConfig.path` and CLI config path from Task 3.

**Produces:** `connect(path: Path) -> sqlite3.Connection`, `apply_migrations(connection, directory: Path) -> list[str]`, and working `home-concierge migrate`.

- [ ] **Step 1: Write a failing migration test**

Create `tests/test_migrations.py`:

```python
from pathlib import Path

from home_concierge.db.connection import connect
from home_concierge.db.migrations import apply_migrations


def test_initial_migration_creates_pipeline_tables(tmp_path: Path) -> None:
    connection = connect(tmp_path / "home.db")

    applied = apply_migrations(connection, Path("migrations"))
    tables = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }

    assert applied == ["001_initial.sql"]
    assert {
        "audio_chunks",
        "transcriptions",
        "tasks",
        "dispatch_attempts",
        "schema_migrations",
    } <= tables
```

- [ ] **Step 2: Run the test to verify failure**

Run:

```bash
uv run pytest tests/test_migrations.py -v
```

Expected: FAIL because database modules do not exist.

- [ ] **Step 3: Write the initial migration**

Create `migrations/001_initial.sql` with `CREATE TABLE` statements for:

```sql
CREATE TABLE IF NOT EXISTS schema_migrations (
  version TEXT PRIMARY KEY,
  applied_at TEXT NOT NULL
);
```

Create `audio_chunks`, `transcriptions`, `tasks`, and `dispatch_attempts` exactly with the columns and statuses in `docs/superpowers/specs/2026-07-07-python-port-design.md`. Use `TEXT` UUID primary keys, `TEXT NOT NULL` ISO-8601 timestamps, foreign keys from transcriptions to audio chunks, tasks to transcriptions, and dispatch attempts to tasks. Enable foreign keys from the connection, not in the migration.

- [ ] **Step 4: Implement migration functions**

Create `src/home_concierge/db/connection.py`:

```python
from pathlib import Path
import sqlite3


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection
```

Create `src/home_concierge/db/migrations.py` that:

1. creates `schema_migrations` if absent;
2. gets `*.sql` files in lexicographic order;
3. skips an already recorded filename;
4. calls `connection.executescript(file.read_text())` and inserts the filename plus `datetime.now(timezone.utc).isoformat()` in one transaction;
5. returns filenames applied by this invocation.

Wire `migrate` in `cli.py` to load config, call `connect(config.database.path)`, run `apply_migrations(connection, Path("migrations"))`, and print each applied filename. Running it a second time must succeed and print no applied migration.

- [ ] **Step 5: Verify migration behavior**

Run:

```bash
uv run pytest tests/test_migrations.py -v
uv run home-concierge --config config.example.toml migrate
uv run ruff check .
uv run pyrefly check
```

Expected: unit test passes. The CLI may fail only if the example’s configured directory is intentionally unavailable; if so, create a test-local config for the CLI test instead of weakening configuration validation.

- [ ] **Step 6: Commit database migrations**

Run:

```bash
git add migrations src/home_concierge/db src/home_concierge/cli.py tests/test_migrations.py
git commit -m "feat: add sqlite migrations"
```

## Task 5: Add SQLite repository functions for the pipeline records

**Files:**
- Create: `src/home_concierge/db/repository.py`
- Create: `tests/test_repository.py`

**Consumes:** SQLite schema and `connect` from Task 4.

**Produces:** focused functions used by later workers: `create_audio_chunk`, `mark_audio_chunk`, `create_transcription`, `mark_transcription`, `create_task`, and `record_dispatch_attempt`.

- [ ] **Step 1: Write failing repository tests**

Create `tests/test_repository.py`:

```python
from pathlib import Path

from home_concierge.db.connection import connect
from home_concierge.db.migrations import apply_migrations
from home_concierge.db.repository import create_audio_chunk, create_transcription, create_task


def test_pipeline_records_keep_their_parent_ids(tmp_path: Path) -> None:
    connection = connect(tmp_path / "home.db")
    apply_migrations(connection, Path("migrations"))

    audio_id = create_audio_chunk(connection, "wyoming", "/tmp/chunk.wav", 500, 16_000)
    transcription_id = create_transcription(
        connection, audio_id, "faster_whisper", "tiny", "buy milk"
    )
    task_id = create_task(connection, transcription_id, "buy milk", None, "normal")

    task = connection.execute(
        "SELECT transcription_id, status FROM tasks WHERE id = ?", (task_id,)
    ).fetchone()
    assert task["transcription_id"] == transcription_id
    assert task["status"] == "pending"
```

- [ ] **Step 2: Run the test to verify failure**

Run:

```bash
uv run pytest tests/test_repository.py -v
```

Expected: FAIL because `repository.py` does not exist.

- [ ] **Step 3: Implement the repository functions**

Create `src/home_concierge/db/repository.py`. Each create function generates `str(uuid.uuid4())`, writes one SQL statement, commits, and returns the ID. Timestamp values use `datetime.now(timezone.utc).isoformat()`.

Public functions and signatures:

```python
def create_audio_chunk(
    connection: sqlite3.Connection, source: str, file_path: str, duration_ms: int, sample_rate: int
) -> str: ...
def mark_audio_chunk(
    connection: sqlite3.Connection, chunk_id: str, status: str, error: str | None = None
) -> None: ...
def create_transcription(
    connection: sqlite3.Connection, audio_chunk_id: str, provider: str, model: str, text: str
) -> str: ...
def mark_transcription(
    connection: sqlite3.Connection, transcription_id: str, status: str, error: str | None = None
) -> None: ...
def create_task(
    connection: sqlite3.Connection,
    transcription_id: str,
    text: str,
    due_date: str | None,
    priority: str,
) -> str: ...
def record_dispatch_attempt(
    connection: sqlite3.Connection,
    task_id: str,
    adapter_name: str,
    adapter_type: str,
    status: str,
    error: str | None = None,
) -> str: ...
```

Use parameterized SQL only. Do not create a generic repository class or ORM abstraction.

- [ ] **Step 4: Verify repository tests and quality**

Run:

```bash
uv run pytest tests/test_repository.py -v
uv run ruff format src/home_concierge/db/repository.py tests/test_repository.py
uv run ruff check .
uv run pyrefly check
```

Expected: all checks pass.

- [ ] **Step 5: Commit repository support**

Run:

```bash
git add src/home_concierge/db/repository.py tests/test_repository.py
git commit -m "feat: add pipeline repository"
```

## Task 6: Define Redis stream message contracts

**Files:**
- Create: `src/home_concierge/queue/__init__.py`
- Create: `src/home_concierge/queue/messages.py`
- Create: `src/home_concierge/queue/redis_streams.py`
- Create: `tests/test_queue_messages.py`

**Consumes:** Redis dependency from Task 2.

**Produces:** stable stream constants, immutable message models, message serialization/deserialization, and minimal Redis group/read/ack helpers for later workers.

- [ ] **Step 1: Write failing message round-trip tests**

Create `tests/test_queue_messages.py`:

```python
from home_concierge.queue.messages import (
    TranscriptionMessage,
    decode_transcription,
    encode_transcription,
)


def test_transcription_message_round_trips_to_redis_fields() -> None:
    message = TranscriptionMessage(id="transcription-1")

    fields = encode_transcription(message)

    assert fields == {"transcription_id": "transcription-1"}
    assert decode_transcription(fields) == message
```

- [ ] **Step 2: Run the test to verify failure**

Run:

```bash
uv run pytest tests/test_queue_messages.py -v
```

Expected: FAIL because queue modules do not exist.

- [ ] **Step 3: Implement messages and Redis helpers**

Create `src/home_concierge/queue/messages.py` with frozen dataclasses:

```python
@dataclass(frozen=True)
class TranscriptionMessage:
    id: str


@dataclass(frozen=True)
class TaskMessage:
    id: str
```

Use Redis fields `transcription_id` and `task_id` respectively. Each decode function takes `Mapping[str, str]`, raises `ValueError` when its required field is missing or blank, and returns its matching message type.

Create `src/home_concierge/queue/redis_streams.py` with constants:

```python
TRANSCRIPTIONS_STREAM = "transcriptions"
TASKS_STREAM = "tasks"
```

Add narrowly scoped functions:

```python
def make_client(host: str, port: int) -> redis.Redis[str]: ...
def ensure_group(client: redis.Redis[str], stream: str, group: str) -> None: ...
def read_one(
    client: redis.Redis[str], stream: str, group: str, consumer: str, timeout_ms: int = 5000
) -> tuple[str, dict[str, str]] | None: ...
def acknowledge(client: redis.Redis[str], stream: str, group: str, message_id: str) -> None: ...
```

`ensure_group` ignores only Redis `BUSYGROUP`; `read_one` uses `xreadgroup(..., {stream: ">"}, count=1, block=timeout_ms)`.

- [ ] **Step 4: Verify contracts**

Run:

```bash
uv run pytest tests/test_queue_messages.py -v
uv run ruff check .
uv run pyrefly check
```

Expected: all checks pass. No live Redis test is required in this foundation plan.

- [ ] **Step 5: Commit Redis contracts**

Run:

```bash
git add src/home_concierge/queue tests/test_queue_messages.py
git commit -m "feat: add redis stream contracts"
```

## Task 7: Implement `status` and finish the foundation documentation

**Files:**
- Create: `src/home_concierge/status.py`
- Modify: `src/home_concierge/cli.py`
- Modify: `tests/test_cli.py`
- Modify: `README.md`

**Consumes:** config loader, SQLite connection/migrations, and Redis client.

**Produces:** `collect_status(config: AppConfig) -> tuple[StatusCheck, ...]` and a `home-concierge status` command that reports dependency checks without exposing secrets.

- [ ] **Step 1: Write failing status CLI tests**

Append to `tests/test_cli.py`:

```python
def test_status_reports_config_error_for_missing_file() -> None:
    result = CliRunner().invoke(app, ["--config", "/missing/config.toml", "status"])

    assert result.exit_code == 1
    assert "config" in result.output.lower()
```

- [ ] **Step 2: Run the test to verify failure**

Run:

```bash
uv run pytest tests/test_cli.py::test_status_reports_config_error_for_missing_file -v
```

Expected: FAIL because `status` currently raises a placeholder exit.

- [ ] **Step 3: Implement dependency status checks**

Create `src/home_concierge/status.py`:

```python
@dataclass(frozen=True)
class StatusCheck:
    name: str
    ok: bool
    detail: str


def collect_status(config: AppConfig) -> tuple[StatusCheck, ...]: ...
```

Return checks for:

1. SQLite connection and `schema_migrations` availability.
2. Redis `ping()`.
3. Audio storage directory existence/creatability and byte/file count computed with `Path.rglob("*")` filtered to files.
4. configured transcription provider, extraction provider, and enabled adapter names/types; report identifiers only, never resolved token values.

In `cli.py`, make `status` load config. For a missing/unreadable config, print `config: failed: <exception message>` to stderr and exit 1. For loaded config, print one line per `StatusCheck` as `name: ok: detail` or `name: failed: detail`; exit 0 only when all checks are `ok`.

Update README with:

```bash
uv run home-concierge --config config.toml migrate
uv run home-concierge --config config.toml status
```

- [ ] **Step 4: Run full verification**

Run:

```bash
uv run pytest -v
uv run ruff format .
uv run ruff check .
uv run pyrefly check
```

Expected: pytest passes, ruff makes no further changes after its formatting pass, and pyrefly reports no type errors.

- [ ] **Step 5: Commit the foundation completion**

Run:

```bash
git add README.md src/home_concierge/status.py src/home_concierge/cli.py tests/test_cli.py
git commit -m "feat: add service status command"
```

## Completion criteria

- Root Git repository exists; previous Clojure checkout is under `legacy/home-concierge-clj/`.
- `uv sync` works under Python 3.12.
- `uv run pytest`, `uv run ruff check .`, and `uv run pyrefly check` pass.
- Config parses TOML and resolves Home Assistant tokens only through environment variables.
- SQL migration creates all foundation tables and is idempotent.
- Repository functions persist linked audio/transcription/task/dispatch records.
- Redis stream field contracts are centralized and tested.
- `home-concierge migrate` and `home-concierge status` exist.
- No commits are pushed.
