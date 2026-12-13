# Python Port Design

Date: 2026-07-07
Updated: 2026-12-10. The `audio` and `transcribe` workers are replaced by the `serve` command (a Wyoming STT server). Home Assistant is a Wyoming client: it connects to an STT server, sends the audio of one voice command and waits for the text on the same connection. Thus transcription cannot go through a Redis queue. Only the work after transcription is asynchronous.

## Goal

Port Home Concierge from the current Clojure/Python split into a long-term Python application. This is not a line-for-line Clojure translation. The project is early-stage, so the port should establish clean Python packaging, configuration, worker boundaries, observability, and provider seams.

Project constraints:

- Do not run git commands or commits; the user manages git manually.
- Prefer functional Python style where practical.
- Target a constrained LXC environment, roughly 4 GB RAM.
- Home Assistant and the voice satellite handle wake-word detection and end-of-speech detection.
- Audio comes from Home Assistant over the Wyoming protocol, not from a microphone attached to the LXC. Home Concierge is the STT server that Home Assistant connects to.

## Recommended approach

Build a modular Python package with a Redis-stream pipeline and provider seams.

The app supports both:

- `home-concierge run` for local all-in-one testing.
- Separate worker commands for production-style operation.

Redis streams are always used, even in all-in-one mode. This keeps one execution model across local and split-worker operation.

## Runtime architecture

Pipeline:

```text
Voice satellite (for example M5Stack Atom Echo)
        |  ESPHome API: audio of one voice command
        v
Home Assistant Assist pipeline
        |  Wyoming STT, TCP port 10300
        v
[serve: Wyoming STT server, faster-whisper]
        |  1. transcript back to Home Assistant (same connection)
        |  2. then: save audio + transcription record
        v
Redis: transcriptions
        |
        v
[extraction worker: Ollama initially]
        |
        v
Redis: tasks
        |
        v
[dispatch worker: pluggable adapters]
        |
        v
Home Assistant todo / future adapters
```

SQLite stores durable state:

- received audio metadata (one record for each voice command)
- transcription records
- extracted tasks
- dispatch attempts/results
- migration versions

`home-concierge run` starts the STT server and all workers in one process for simplicity. Each part remains independently runnable so subprocess supervision or systemd/container orchestration can be added later without redesign.

## CLI

Use one console command:

```bash
home-concierge --config config.toml run
home-concierge --config config.toml serve
home-concierge --config config.toml extract
home-concierge --config config.toml dispatch
home-concierge --config config.toml migrate
home-concierge --config config.toml status
```

`HOME_CONCIERGE_CONFIG` can provide the default config path. Command-line options of `serve` (`--uri`, `--model`, `--language`, `--device`, `--compute-type`, `--beam-size`) override the `[stt]` config values. The root option `--debug` sets DEBUG logging.

Commands:

- `run`: start the STT server and all workers in one process.
- `serve`: run the Wyoming STT server. Reply to Home Assistant with the transcript, then save the audio and the transcription and publish a transcription message.
- `extract`: consume transcriptions and produce task messages.
- `dispatch`: consume tasks and call configured task adapters.
- `migrate`: apply SQL migrations.
- `status`: inspect config, Redis, DB, providers, adapters, and recent pipeline activity.

## Project layout

New Python project files should live at the repository root, currently `/Users/gawleaks/Workspace/home-concierge`. The new Python package and CLI must not use the old `clj` suffix.

Target layout:

```text
home-concierge/
  AGENTS.md
  pyproject.toml
  uv.lock
  README.md
  config.example.toml

  src/
    home_concierge/
      __init__.py
      __main__.py
      cli.py
      config.py
      logging.py
      wyoming_stt.py

      db/
        __init__.py
        connection.py
        migrations.py
        repository.py

      queue/
        __init__.py
        redis_streams.py
        messages.py

      audio/
        __init__.py
        storage.py
        retention.py

      extraction/
        __init__.py
        core.py
        ollama_provider.py

      dispatch/
        __init__.py
        core.py
        registry.py
        home_assistant.py

      workers/
        __init__.py
        extract.py
        dispatch.py
        runner.py
        status.py

  migrations/
    001_initial.sql

  tests/
    test_config.py
    test_migrations.py
    test_queue_messages.py
    test_audio_retention.py
    test_wyoming_stt.py
    test_dispatch_home_assistant.py
    test_cli.py

  docs/
    superpowers/
      specs/
        2026-07-07-python-port-design.md

  legacy/
    home-concierge-clj/
```

During migration, existing Clojure code may be moved under `legacy/home-concierge-clj/` or removed once the Python pipeline works. New Python imports use `home_concierge`, the distribution name is `home-concierge`, and the CLI command is `home-concierge`.

`wyoming_stt.py` holds the Wyoming STT handler, the faster-whisper transcriber and `run()`. Split it into a `transcription/` package only when a second STT provider is added.

## Python project tooling

Use Python 3.12 for development and deployment.

Use `uv` for project management because it is fast, simple, works well with `pyproject.toml`, and fits venv-first LXC deployment while keeping a good future container story.

Tooling:

- Python: 3.12
- Project/dependency manager: uv
- Formatter/linter: ruff
- Type checker: pyrefly
- Test runner: pytest

Recommended commands:

```bash
uv sync
uv run ruff format .
uv run ruff check .
uv run pyrefly check
uv run pytest
```

`pyproject.toml` should include at least:

```toml
[project]
name = "home-concierge"
requires-python = ">=3.12,<3.13"

[tool.ruff]
line-length = 100
```

Pyrefly configuration can start minimal and be tightened as the codebase stabilizes.

## Configuration

Use TOML for app configuration. Use environment variables for secrets.

Example shape:

```toml
[redis]
host = "localhost"
port = 6379

[database]
path = "/var/lib/home-concierge/home-concierge.db"

[audio]
storage_dir = "/var/lib/home-concierge/audio"

[audio.retention]
max_files = 500
max_total_mb = 2048

[stt]
uri = "tcp://0.0.0.0:10300"
model = "small"
language = "pl"
device = "cpu"
compute_type = "int8"
beam_size = 5

[extraction]
provider = "ollama"
model = "gemma3:4b"
url = "http://localhost:11434"

[adapters.shopping]
type = "home_assistant"
enabled = true
url = "http://homeassistant.local:8123"
token_env = "HOME_ASSISTANT_TOKEN"
todo_list = "shopping_list"
```

Secrets are referenced by environment variable name. Secret values should not be written into config files.

## Module seams

The design uses small interfaces at places likely to vary.

### Wyoming STT server (`serve`)

Home Assistant connects to the server once for each voice command. The event order is:

1. `describe` → the server replies with `info` (ASR program, model, languages). Home Assistant uses this when the integration is added and at startup.
2. `transcribe` (optional language) → `audio-start` → `audio-chunk`... → `audio-stop`.
3. The server replies with `transcript` and closes the connection.

Behavior:

- Convert all audio to 16 kHz, 16-bit, mono PCM before transcription.
- Use the language from `transcribe`. If it is missing, use the configured default.
- Run one transcription at a time, to limit CPU and RAM use in the LXC.
- Reply to Home Assistant first. Then give each non-empty transcript and its audio duration to a sink.
- The sink saves the audio and the transcription record and publishes to `transcriptions`. It must not delay the reply to Home Assistant.
- No VAD and no chunking: `audio-stop` marks the end of one voice command. The satellite and Home Assistant detect the end of speech.

Home Concierge does not do wake-word detection. Home Assistant and the satellite own wake-word handling.

Home Assistant setup:

- Add the Wyoming Protocol integration with the LXC host and port 10300.
- In the Assist pipeline, select the Home Concierge STT entity.
- Set the TTS engine to none. Home Concierge uses the text; a spoken reply is not necessary.

### Transcription seam

Interface intent:

```python
type Transcriber = Callable[[bytes, str], str]  # 16 kHz mono PCM, language -> text
```

Initial provider:

- `faster-whisper`, CPU-oriented, configurable model size.
- Default to `small` with `int8` compute type. It fits in the 4 GB LXC. `tiny` and `base` give too many errors in Polish.
- Load the model once when the server starts, not once for each request.

Future providers:

- remote HTTP transcription
- other local STT engines

### Task extraction seam

Interface intent:

```python
TaskExtractor.extract(transcription: Transcription) -> list[ExtractedTask]
```

Initial provider:

- local Ollama
- configurable model
- structured JSON output
- temperature `0`

Future providers:

- remote LLM
- OpenAI-compatible endpoint
- rule-based/local fallback

### Dispatch adapter seam

Interface intent:

```python
TaskAdapter.dispatch(task: Task) -> DispatchResult
```

Initial adapter:

- Home Assistant todo list.

Future adapters:

- CalDAV
- email or messaging targets
- other task systems

Adapter registration should start simple: built-in registry keyed by adapter `type`, with config-driven enabled adapters. Avoid a heavy external plugin framework until external adapters exist.

## Redis streams

Default streams:

- `transcriptions`: produced by `serve`, consumed by extraction worker.
- `tasks`: produced by extraction worker, consumed by dispatch worker.

Stream names may be configurable, but defaults should be stable.

Message serialization/deserialization should be centralized so stream field names are not scattered across workers.

## SQLite schema

Use simple SQL migrations tracked by a `schema_migrations` table.

Initial tables:

### `audio_chunks`

One record for each voice command received by `serve`.

- `id`
- `source`
- `file_path`
- `duration_ms`
- `sample_rate`
- `received_at`
- `status`: `received`, `transcribed`, `failed`, `pruned`
- `error`

### `transcriptions`

- `id`
- `audio_chunk_id`
- `provider`
- `model`
- `text`
- `created_at`
- `status`
- optional raw provider metadata JSON

### `tasks`

- `id`
- `transcription_id`
- `text`
- `due_date`
- `priority`
- `status`: `pending`, `dispatched`, `failed`
- `created_at`

### `dispatch_attempts`

- `id`
- `task_id`
- `adapter_name`
- `adapter_type`
- `status`: `succeeded`, `failed`
- `error`
- `created_at`

### `schema_migrations`

- applied migration version tracking

## Audio retention

Store the audio of each voice command on disk for debugging and reprocessing.

Retention supports both a file-count limit and total-size limit:

```toml
[audio.retention]
max_files = 500
max_total_mb = 2048
```

After a new audio file is saved, delete oldest audio files until both limits are satisfied. Keep DB records for deleted files, but mark them `pruned` and clear or invalidate the file path.

## Error handling

- If transcription in `serve` fails, the connection closes without a transcript, Home Assistant shows an STT error, and the audio record is marked `failed`.
- If the sink fails after the reply, log the transcript text with the error, so the text is not lost without a trace.
- Workers acknowledge Redis messages after successful processing, intentional skip, or a failure that has been durably recorded in SQLite.
- Missing or invalid input messages are logged, marked failed when tied to a DB record, then acknowledged to avoid infinite poison-message loops.
- Transcription and extraction failures mark associated DB records failed, store enough error text for debugging, and acknowledge the Redis message because automatic retry is out of scope for the first version.
- Dispatch tries each enabled adapter once.
- If at least one dispatch adapter succeeds, the task becomes `dispatched`.
- If all dispatch adapters fail, the task becomes `failed`.
- Each adapter attempt is recorded in `dispatch_attempts`.
- No automatic retry in the first version.

## Observability

First version includes logs plus a status command.

Logging:

- Write logs to stdout/stderr.
- Include worker name, record ID, provider/adapter name, and error context where relevant.
- Avoid logging secret values.

`home-concierge status` reports:

- config loaded
- Redis reachable
- DB reachable and migrated
- audio storage usage and retention settings
- recent record counts per pipeline stage
- recent failures, if any
- configured providers/adapters without exposing secrets

No metrics endpoint is required in the first version.

## Testing

Use pytest. Test primarily through module interfaces.

Coverage areas:

- config loading and environment secret resolution
- SQL migrations creating expected schema
- Redis message serialization/deserialization
- audio retention pruning by file count and total size
- Wyoming STT handler over TCP with a fake transcriber: `describe`, audio conversion, language, `transcript` reply and sink call
- faster-whisper provider can have narrow smoke/integration coverage if practical
- Ollama extraction provider parsing with fake provider responses
- Home Assistant adapter with mocked HTTP responses
- CLI smoke tests for `migrate`, `status`, and worker startup wiring
- worker error handling and message acknowledgment behavior

## Deployment

Design for both venv-first and future container deployment.

Venv-first:

- install with uv in the LXC
- run commands directly or under systemd
- config path supplied with `--config` or `HOME_CONCIERGE_CONFIG`

Container-friendly choices:

- logs to stdout/stderr
- no hardcoded host paths except overridable defaults
- secrets via environment variables
- package metadata in `pyproject.toml`

## Migration path from current project

Because the project is early-stage, prioritize the new Python design over compatibility with the old Clojure internals.

Implementation order:

1. Create root-level Python package/tooling foundation with uv, ruff, pyrefly, pytest.
2. Add TOML config loading and environment secret resolution.
3. Add SQL migration runner and initial SQLite schema.
4. Add Redis stream message module.
5. Add the Wyoming STT server (`serve`) with the `faster-whisper` transcriber. Done 2026-12-10; the sink only logs.
6. Add audio storage and retention, and connect the `serve` sink to SQLite and the `transcriptions` stream.
7. Add extraction worker with Ollama provider seam.
8. Add dispatch worker with Home Assistant adapter and registry seam.
9. Add `run` and `status` commands.
10. Verify the Python pipeline end-to-end.
11. Archive or remove Clojure code after Python replacement is working.

## Non-goals for first version

- No wake-word detection or VAD in Home Concierge.
- No streaming transcripts (`supports_transcript_streaming` stays false).
- No automatic retry/dead-letter system beyond marking records failed.
- No external plugin framework for adapters yet.
- No web UI.
- No metrics/health HTTP endpoint.
- No ORM unless a future need appears.
