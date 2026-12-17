# Home Concierge: Voice Command to Task — Design

## 1. Goal

A user speaks a command to a voice satellite, for example *"Dodaj mleko do listy zakupów"* ("Add milk to the shopping list"). Home Concierge changes the speech to text, finds the tasks in the text, adds each task to a Home Assistant todo list and sends a Home Assistant notification.

A successful run gives the user two results:

1. a new item in the Home Assistant todo list;
2. a Home Assistant notification that tells which item was added.

Home Concierge does not need a spoken reply. The pipeline still has a TTS engine (Piper), because Home Assistant requires one for ESPHome satellites (section 10); the satellite speaks only the conversation agent's reply.

## 2. Constraints

- Home Concierge runs in a Proxmox LXC with approximately 4 GB RAM.
- Home Assistant and the voice satellite do wake-word detection and end-of-speech detection. Home Concierge does neither.
- Audio comes from Home Assistant over the Wyoming protocol. Home Concierge is the speech-to-text (STT) server that Home Assistant connects to.
- Python 3.12, uv, ruff, pyright, pytest.
- Prefer functional Python style where practical.
- The agent does not run git commands. The user manages git.
- Secrets come from environment variables, never from config files.

## 3. Components

| Component | Where it runs | Function |
|-----------|---------------|----------|
| M5Stack Atom Echo | on the network (ESPHome) | Detects the wake word on the device, records the voice command, sends audio to Home Assistant |
| Home Assistant | HAOS VM, `homeassistant.local` | Runs the Assist pipeline, calls the STT server, keeps the todo lists, sends notifications |
| `home-concierge serve` | LXC | Wyoming STT server (faster-whisper) |
| `home-concierge extract` | LXC | Finds tasks in a transcript (LLM) |
| `home-concierge dispatch` | LXC | Adds the todo item and sends the notification through the Home Assistant API |
| Redis | LXC | Streams between `serve`, `extract` and `dispatch` |
| SQLite | LXC | Durable state of every step |
| LLM endpoint | OpenCode Go (cloud) or a local llama.cpp server | Task extraction, through an OpenAI-compatible chat completions API |

## 4. Data flow

Sequence of one voice command, with the failure branches. The arrows after the note are asynchronous: Home Assistant does not wait for them.

```mermaid
%%{init: {'theme': 'default'}}%%
%% Fixed light theme and a white rect behind the messages: readable in light and dark mode.
sequenceDiagram
    autonumber
    participant E as Atom Echo
    participant HA as Home Assistant
    participant S as serve
    participant K as serve sink<br/>(worker thread)
    participant DB as SQLite
    participant R as Redis
    participant X as extract
    participant L as LLM provider
    participant D as dispatch

    rect rgb(255, 255, 255)
        E->>HA: wake word detected, audio (ESPHome API)
        HA->>S: transcribe, audio-start, audio-chunk..., audio-stop (Wyoming)
        S->>S: faster-whisper, one transcription at a time
        alt transcription OK
            S-->>HA: transcript (real text)
            HA->>HA: conversation agent matches intents, result ignored
        else transcription failed
            S--xHA: close without transcript (STT error)
        end
        Note over HA,S: Home Assistant waits only until here (synchronous)

        S-)K: utterance (empty text is dropped)
        K->>K: save WAV file
        K->>DB: audio_chunks + transcriptions, one transaction<br/>(failed: audio_chunks only, status failed)
        opt transcription OK
            K->>R: XADD transcriptions {transcription_id}
        end
        K->>K: delete oldest WAV files over the limits
        K->>DB: mark their audio_chunks pruned

        R->>X: XREADGROUP transcriptions
        X->>DB: read transcription (skip if processed)
        X->>L: chat completions
        L-->>X: JSON tasks
        alt one or more tasks
            X->>DB: tasks records, transcription extracted
            X->>R: XADD tasks {task_id}, one per task
        else no tasks
            X->>DB: transcription no_tasks
            X->>HA: notify "No task found in: <transcript>"
        else LLM error or invalid reply
            X->>DB: transcription failed
            X->>HA: notify "Could not process: <transcript>"
        end
        X->>R: XACK

        R->>D: XREADGROUP tasks
        D->>DB: read task (skip if not pending)
        D->>HA: todo.add_item (date in text if the list has no due dates)
        alt item added
            D->>HA: notify "Added to <list>: <task>"
        else item not added
            D->>HA: notify "Could not add: <task>"
        end
        D->>DB: dispatch_attempts (todo, notify) + task dispatched or failed,<br/>one transaction
        D->>R: XACK
    end
```

Steps:

1. The satellite detects the wake word and streams the voice command to Home Assistant.
2. Home Assistant opens a Wyoming connection to `serve` and sends the audio.
3. `serve` transcribes the audio and sends the real transcript back on the same connection. The Wyoming protocol requires this reply: Home Assistant waits for it, so this step is synchronous. Without it, the pipeline fails at the STT stage.
4. After the reply, the `serve` sink saves the audio file, writes the `audio_chunks` and `transcriptions` records and publishes the transcription ID to the `transcriptions` stream.
5. `extract` reads the transcription, asks the LLM for the tasks, writes one `tasks` record for each task and publishes each task ID to the `tasks` stream.
6. `dispatch` adds the task to the todo list and then sends the notification. It writes one `dispatch_attempts` record for each action.
7. If a step after the transcript fails, or no task is found, the user gets a failure notification (section 9).

Only step 3 is in the path that the user waits for. Steps 4 to 6 are asynchronous.

## 5. CLI

One console command, `home-concierge`:

```bash
home-concierge [--debug] [--config config.toml] run
home-concierge [--debug] [--config config.toml] serve [--uri ...] [--model ...] [--language ...]
home-concierge [--debug] [--config config.toml] extract
home-concierge [--debug] [--config config.toml] dispatch
home-concierge [--debug] [--config config.toml] migrate
home-concierge [--debug] [--config config.toml] status
```

- `run`: starts `serve`, `extract` and `dispatch` in one process. The STT server runs in the asyncio loop, the two workers in daemon threads. If a worker fails at startup or stops, the whole process stops with exit code 1, so systemd can restart it.
- `serve`: Wyoming STT server.
- `extract`: transcriptions → tasks.
- `dispatch`: tasks → todo item + notification.
- `migrate`: applies SQL migrations.
- `status`: checks each part on its own and prints `OK` or `FAIL` with details: config; SQLite (read-only: migrations applied, record counts by status, the 5 newest failures of all steps); Redis (stream lengths and pending messages of each worker group); LLM provider (model list and selected model); Home Assistant (token, todo list, notify entities). Exit code 1 when a check fails.

`HOME_CONCIERGE_CONFIG` gives the default config path. Command-line options override config values.

## 6. Wyoming STT server (`serve`)

Home Assistant opens one connection for each voice command. Event order:

1. `describe` → the server replies with `info` (ASR program, model, languages). Home Assistant sends it when the integration is added and at startup.
2. `transcribe` (optional language) → `audio-start` → `audio-chunk`... → `audio-stop`.
3. The server replies with `transcript` and closes the connection.

Behavior:

- Convert all audio to 16 kHz, 16-bit, mono PCM before transcription.
- Use the language from `transcribe`. If it is missing, use the configured default (`pl`).
- Run one transcription at a time, to limit CPU and RAM use.
- Load the model once when the server starts.
- Reply to Home Assistant first. Then give each non-empty transcript to the sink. The sink must not delay the reply.
- Default model: faster-whisper `small` with `int8`. `tiny` and `base` make too many errors in Polish.

Transcriber interface:

```python
type Transcriber = Callable[[bytes, str], str]  # 16 kHz mono PCM, language -> text
type UtteranceSink = Callable[[Utterance], None]  # pcm, language, text (None on failure), error
```

Sink (`sink.py`), in a worker thread after the reply. It gets each utterance with text and each failed transcription; empty transcripts are dropped:

1. Save the audio as `<storage_dir>/<UTC timestamp>.wav` (16 kHz, 16-bit, mono).
2. In one transaction: add the `audio_chunks` record (`transcribed` or `failed` with the error) and, when there is text, the `transcriptions` record.
3. Publish the transcription ID to the `transcriptions` stream.
4. Delete the oldest WAV files over the retention limits and mark their records `pruned`.

Each sink call opens its own SQLite connection, because the calls run in different threads.

## 7. Task extraction (`extract`)

- Read a transcription message, then load the text from SQLite. A transcription that is missing or not `transcribed` any more (already processed) is skipped, so a message read two times does not make duplicate tasks.
- Ask the LLM for structured JSON: a list of tasks, each with `text`, `list` (the todo list entity), an optional `due_date` (`YYYY-MM-DD`) and an optional `due_time` (`HH:MM`). Temperature `0`. Give the current date and weekday in the prompt, so that "jutro" ("tomorrow") becomes a date; a time without a day means today. Give the configured todo lists with their descriptions; the LLM chooses the list that fits each task. The schema allows only the configured entities (`enum`), and the validation rejects any other list and a time without a date. Keep the language of the transcript.
- Validate the reply against the schema. An invalid reply marks the transcription `failed`.
- In one transaction: write one `tasks` record for each task and mark the transcription `extracted`. Then publish each task ID.
- If the LLM returns no tasks, mark the transcription `no_tasks` and publish nothing.
- At startup, `extract` lists the provider's models and selects the model. If this fails, it stops with exit code 1.

Code: `extraction/tasks.py` (prompt, request body, reply validation: pure functions), `extraction/worker.py` (`process` for one transcription, and `run`, which connects the provider, Home Assistant and Redis). HTTP uses the stdlib (`json_http.py`); there is no HTTP library dependency.

### LLM providers

The `[llm]` section of the config selects the provider and the model (section 11). Each provider is a class in `extraction/providers/` that matches this protocol:

```python
@dataclass(frozen=True)
class Model:
    id: str
    chat_completions_url: str


class Provider(Protocol):
    def models(self) -> list[Model]: ...  # only models this app can use
    def headers(self, session_id: str | None = None) -> dict[str, str]: ...  # auth, session
```

- A dict maps the config name to the class: `PROVIDERS = {"opencode": OpenCode, "llamacpp": LlamaCpp}`. An unknown name stops the app with an error that lists the valid names. The config never names a module to import.
- The providers do not send the requests. The shared extraction code sends `POST <chat_completions_url>` with `headers()`, in the OpenAI chat completions format.
- `extract` calls `models()` once at startup, not for each transcript.

Model selection at startup:

1. `model` is set and is in the list: use it.
2. `model` is set and is not in the list: stop with an error that lists the available model IDs.
3. `model` is not set: use the first model in the list and log its ID. The API does not promise a fixed order, so set `model` for OpenCode. Leave it empty only for a provider that serves one model, such as llama.cpp.

Providers:

- **`opencode`** (OpenCode Go, default): `GET <base_url>/models` with `Authorization: Bearer <key>`. Base URL `https://opencode.ai/inference/go/v1`. Keep a model only if `type == "chat"`, `recommended_api == "chat-completions"` and `capabilities.structured_output` is true. The URL is `api["chat-completions"].base_url + "/chat/completions"`, for example `https://opencode.ai/inference/go/openai/v1/chat/completions`. Models that use `/responses` or `/messages` are removed by this filter. Chat completions requests must have the header `x-opencode-session` with a stable ID for each conversation, else OpenCode Go answers HTTP 400 `MissingSessionID`. Each transcription is one conversation and gets a new UUID. All requests send `User-Agent: home-concierge`; Cloudflare in front of opencode.ai blocks the default `Python-urllib` agent. OpenCode Go is designed for coding agents and its traffic is monitored for abuse; this use was accepted on 2026-12-13.
- **`llamacpp`** (local `llama-server`): `GET <base_url>/models`, no API key. The reply has only the model `id`, so the URL is `<base_url>/chat/completions` for each model. Base URL `http://<host>:8080/v1`.

To add a provider, add one module with a class that matches `Provider` and one entry in `PROVIDERS`.

Request JSON output with `response_format` `json_schema` (strict). The schema is also described in the prompt. OpenCode models without structured output are filtered out, and `llama-server` supports `json_schema`, so there is no `json_object` fallback. Always validate the reply in Home Concierge; text around the JSON object, such as a Markdown code fence, is ignored.

Privacy: with OpenCode Go, the transcript text leaves the home network. The audio does not; it stays in the LXC.

## 8. Dispatch (`dispatch`)

For each task, `dispatch` calls two Home Assistant services through the REST API (`POST /api/services/<domain>/<service>`), with a long-lived token from an environment variable:

1. **Todo item:** `todo.add_item` with `entity_id` = the task's todo list (the first configured list for a task without a list, or with a list that is not configured any more). What the list cannot store goes into the item text:
   - list with `SET_DUE_DATETIME_ON_ITEM` (flag 32), date and time: `due_datetime` = `2026-12-14 10:00:00`;
   - list with `SET_DUE_DATE_ON_ITEM` (flag 16): `due_date`, and the time in the text: "Iść do lekarza (10:00)";
   - list with neither (Shopping List): "Kup mleko (2026-12-14)" or "Iść do lekarza (2026-12-14 10:00)".
2. **Notification:** `notify.send_message` with `entity_id` = the configured notify entities, `title` = "Home Concierge", `message` = "Added to <list name>: <task text>". Send it only after step 1 succeeds. For a list in `[home_assistant.reminders] todo_lists`, the success notification goes to the Companion app action instead and adds an Apple Reminder when tapped (section 9).

Result rules:

- The task is `dispatched` when the todo item is added. A failed notification is recorded in `dispatch_attempts` and logged, but it does not change the task status.
- The task is `failed` when the todo item is not added. No success notification is sent.
- Each action is tried once. No automatic retry in the first version.
- At startup, `dispatch` reads the state of each configured todo list (`GET /api/states/<entity>`) for its name and due date and time support. If Home Assistant or the entity is not available, it stops with exit code 1.
- A task that is missing or not `pending` (already dispatched) is skipped. Both `dispatch_attempts` records and the task status are written in one transaction after the two calls.

Code: `dispatch.py` (`process` for one task, `run`); Home Assistant calls in `home_assistant.py`.

## 9. Notifications

One notification for each task. All notifications use `notify.send_message` to the configured notify entities, with the title "Home Concierge". The exception is Apple Reminders, below.

| Event | Sent by | Message |
|-------|---------|---------|
| Todo item added | `dispatch` | "Added to <list name>: <task text>", with " (<date> <time>)" when the task has them |
| Todo item not added | `dispatch` | "Could not add: <task text>", with the same date and time |
| No task found in the transcript | `extract` | "No task found in: <transcript>" |
| Extraction failed (LLM error or invalid reply) | `extract` | "Could not process: <transcript>" |

- The Home Assistant client (`home_assistant.py`) is shared by `extract` and `dispatch`.
- Each notification is recorded in `dispatch_attempts` (`action` = `notify`) when it belongs to a task. Notifications without a task are only logged.
- A failed notification is logged. It never changes the status of a task or a transcription.
- STT failures are not notified. Home Assistant shows them in the Assist pipeline debug view.

### Apple Reminders

Apple Reminders has no public API, and since iOS 13 it does not sync through CalDAV, so Home Assistant cannot add a reminder. An iOS Shortcut on the iPhone adds it. The user starts the Shortcut by tapping the notification.

- Used when `[home_assistant.reminders]` is in the config and the item was added to one of its `todo_lists`. Other lists and failures keep `notify.send_message`.
- `dispatch` calls `notify.<notify_service>` (for example `notify.mobile_app_my_iphone`): `notify.send_message` does not accept `data`. The message is the same "Added to ..." text, and `data.shortcut` is `{"name": <shortcut>, "input": "text", "text": <JSON>}`. The JSON is `{"text": <task text>, "due": "YYYY-MM-DD HH:MM"}`; `due` is missing when the task has no date, and a date without a time gets `default_time` (07:00).
- The `dispatch_attempts` target is `notify.<notify_service>`. After the Shortcut runs, the Companion app fires `ios.shortcut_run` with `status` and `error`; `dispatch` does not read it.
- The Shortcut "Dodaj przypomnienie" (iOS 27): Get Dictionary from the Shortcut Input; get `text` and `due`; if `due` has any value, Get Dates from `due` and Add New Reminder with Alert, trigger type date (not "Godzina", which keeps only the time), value = the dates; otherwise Add New Reminder without an alert.

## 10. Home Assistant setup

1. Add the Wyoming Protocol integration with the LXC host and port 10300.
2. In the Assist pipeline used by the satellite, select the Home Concierge STT entity.
3. Keep a TTS engine (Piper) in the pipeline. An ESPHome satellite runs the pipeline up to the TTS stage, and Home Assistant stops a pipeline without TTS at once: `validation-error`, "the pipeline does not support text-to-speech", before STT (found on 2026-12-13, the satellite LED blinks red).
4. Create a long-lived access token for Home Concierge. Put it in the environment variable named in the config.
5. The Home Assistant Whisper app is not used. It was stopped and set to manual boot on 2026-12-10 (it used about 3.3 GB RAM). Uninstall it after the end-to-end check (section 18, step 9).

After STT, Home Assistant also gives the transcript to its own conversation agent (section 14, decision 5).

## 11. Configuration

Three layers:

1. **One TOML file for each environment, not in git.** It holds all settings that are not secret, including the LLM provider and model.

   | Environment | File |
   |-------------|------|
   | Development (Mac) | `./config.toml` in the repository root |
   | LXC | `/etc/home-concierge/config.toml`, set with `HOME_CONCIERGE_CONFIG` in the systemd unit |
   | Tests | no file; tests build the `Config` object directly |

   The app looks for the file in this order: `--config`, then `HOME_CONCIERGE_CONFIG`, then `./config.toml`. If no file is found, the app stops with an error.

2. **`config.example.toml` in git.** It is the template: development values that work, with comments that show the LXC values. A key that is not in the template does not exist.

3. **Secrets only in environment variables.** The TOML file gives only the variable name (`*_env` keys).
   - Development: `.env` in the repository root, not in git, loaded with `uv run --env-file .env home-concierge ...`.
   - LXC: `/etc/home-concierge/env`, mode `600`, loaded with `EnvironmentFile=` in the systemd unit.

Loading: `tomllib` (stdlib) into frozen dataclasses, validated at startup. An unknown key, an unknown provider name or a missing secret variable stops the app before it opens a port or reads a stream. Example:

```toml
[redis]
host = "localhost"
port = 6379
db = 0                 # another number keeps the streams apart from other apps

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

[llm]
provider = "opencode"                              # or "llamacpp"
base_url = "https://opencode.ai/inference/go/v1"   # llamacpp: "http://<host>:8080/v1"
model = "<model id from /models>"                  # optional; first model when omitted
api_key_env = "OPENCODE_API_KEY"                   # omit for llamacpp
timeout_s = 30

[home_assistant]
url = "http://homeassistant.local:8123"
token_env = "HOME_ASSISTANT_TOKEN"
notify_entities = ["notify.my_iphone"]

# The LLM chooses a list for each task by its description. The first list is the default.
[[home_assistant.todo_lists]]
entity = "todo.powiadomienia"
description = "Everything that is not shopping: appointments, calls, errands, reminders"

[[home_assistant.todo_lists]]
entity = "todo.shopping_list"
description = "Things to buy: food, household and shop items"
```

## 12. Storage

### Redis streams

- `transcriptions`: produced by `serve`, consumed by `extract`.
- `tasks`: produced by `extract`, consumed by `dispatch`.

Message encoding and decoding is in `messages.py`, so stream and field names are defined in one place. A message carries only the record ID: `{"transcription_id": "7"}` or `{"task_id": "12"}`. Decoding ignores extra fields and raises `MessageError` when the ID is missing or is not a positive integer. Clients use `decode_responses=True`.

### SQLite tables

Simple SQL migrations in `src/home_concierge/migrations/` (shipped in the package), applied by `home-concierge migrate` in name order, one transaction each, tracked by `schema_migrations`. Tables are `STRICT`, IDs are `INTEGER PRIMARY KEY`, statuses are checked by `CHECK` constraints, timestamps are ISO-8601 UTC text set by column defaults. Connections use WAL mode and foreign keys.

- `audio_chunks`: one record for each voice command. `id`, `source`, `file_path`, `duration_ms`, `sample_rate`, `received_at`, `status` (`received`, `transcribed`, `failed`, `pruned`), `error`.
- `transcriptions`: `id`, `audio_chunk_id`, `provider`, `model`, `language`, `text`, `created_at`, `status` (`transcribed`, `extracted`, `no_tasks`, `failed`), `error`.
- `tasks`: `id`, `transcription_id`, `text`, `todo_entity`, `due_date`, `due_time`, `status` (`pending`, `dispatched`, `failed`), `created_at`. `todo_entity` and `due_time` came with migration `002`.
- `dispatch_attempts`: `id`, `task_id`, `action` (`todo`, `notify`), `target` (entity ID), `status` (`succeeded`, `failed`), `error`, `created_at`.

### Audio retention

Save the audio of each voice command on disk. After each new file, delete the oldest files until both `max_files` and `max_total_mb` are satisfied. Keep the records of deleted files and mark them `pruned`.

## 13. Error handling

- If transcription fails, `serve` closes the connection without a transcript. Home Assistant shows an STT error. The audio record is marked `failed`.
- If the sink fails after the reply, log the transcript text with the error, so that the text is not lost without a trace.
- Workers acknowledge a Redis message after success, an intentional skip, or a failure that is recorded in SQLite.
- An unexpected error (for example, the database is locked) is logged and the message stays pending. At startup, each worker first handles its own pending messages. Each worker uses one consumer group with one consumer, both named after the worker (`extract`, `dispatch`).
- Invalid messages are logged and acknowledged, so that one bad message cannot stop a stream.
- Failures after the transcript also send a failure notification (section 9).
- Logs go to stdout/stderr. Never log the token.

## 14. Decisions

Decisions (2026-12-10):

1. **Home Assistant STT:** the Whisper app is stopped. Home Concierge is the only STT engine.
2. **Failure feedback:** failures and "no task found" send a notification (section 9).
3. **LLM:** provider classes that match one `Provider` protocol (section 7); OpenCode Go by default, local llama.cpp as the alternative. Provider and model are set in the TOML config. Ollama is not used.
4. **Notifications:** one notification for each task.
5. **Transcript to Home Assistant** (2026-12-11): `serve` sends the real transcript back, not an empty text. An Assist pipeline must have a conversation agent, so Home Assistant still matches intents in each transcript. "Turn on the light" turns the light on. A task command matches no intent, so Home Assistant logs "no intent match" and the satellite LED shows an error. This is accepted: an empty text also shows an error, and the real text keeps the pipeline debug view useful. The task flow does not depend on the conversation agent.

## 15. Project layout

```text
home-concierge/
  pyproject.toml, uv.lock, README.md, config.example.toml, .gitignore
  src/home_concierge/
    __init__.py
    __main__.py
    cli.py
    config.py
    wyoming_stt.py
    home_assistant.py   REST client: states, notify.send_message, todo.add_item
    dispatch.py    dispatch worker
    status.py      status checks and report
    json_http.py   JSON over HTTP (stdlib urllib) for the LLM and Home Assistant
    database.py    connect, migrate, record functions
    migrations/    001_initial.sql, 002_task_list_and_time.sql
    messages.py    Redis stream names, message encoding, publish, consume
    audio_files.py WAV storage and retention
    sink.py        serve sink: audio file, records, transcriptions stream, retention
    extraction/    tasks.py (prompt, reply validation), worker.py (extract worker)
      providers/   __init__.py (PROVIDERS), provider.py (Model, Provider, select_model),
                   opencode.py, llamacpp.py
  tests/
  docs/specs/
  home-concierge-clj/   legacy code, to be archived or removed
```

Add a package only when its first module is written. Split `wyoming_stt.py` only when a second STT provider is added.

## 16. Testing

- Wyoming STT handler over TCP with a fake transcriber: `describe`, audio conversion, language, `transcript` reply, sink call.
- CLI smoke tests.
- Config loading: file lookup order, unknown key, missing secret variable.
- Provider model lists from recorded `/models` replies: OpenCode filter and URL, llama.cpp URL.
- Model selection: configured model found, configured model not found, no model configured.
- SQL migrations create the expected schema.
- Redis message encoding and decoding.
- Audio retention by file count and total size.
- Extraction with fake chat completions responses: tasks, no tasks, invalid JSON, HTTP error.
- Dispatch with mocked Home Assistant HTTP responses: success, todo failure, notification failure.
- Each failure notification of section 9 is sent once.
- Worker acknowledgment and error handling.

## 17. Deployment

- Install with `uv sync` in the LXC. Step-by-step install and update: `README.md`, section "Install in the LXC".
- Run `home-concierge run` as one systemd unit, `deploy/home-concierge.service`. It runs `migrate` before each start and restarts on failure.
- Config in `/etc/home-concierge/config.toml` (`HOME_CONCIERGE_CONFIG`). Home Assistant token and LLM API key in `/etc/home-concierge/env` (mode `600`, `EnvironmentFile=`). See section 11.

## 18. Status and implementation order

1. Root uv project, CLI and `serve` with faster-whisper. **Done.**
2. TOML config, `config.example.toml` and secret resolution. **Done.** `serve` reads the `[stt]` section.
3. SQLite migrations. **Done.** Record functions were added in step 5.
4. Redis message contracts. **Done.** `publish` was added in step 5; the consumer group functions come with `extract` in step 6.
5. `serve` sink: audio storage, retention, record functions, `transcriptions` stream. **Done.** Checked locally with a real Redis and the `tiny` model.
6. `extract` worker with the `opencode` and `llamacpp` providers and failure notifications. **Done.** Checked locally with Redis and fake LLM and Home Assistant servers; not yet checked with the real OpenCode Go API.
7. `dispatch` worker: todo item, success and failure notifications. **Done.** Checked locally with Redis, `extract` and `dispatch` together, and fake LLM and Home Assistant servers.
8. `run` and `status` commands. **Done.** Checked locally: `run` with the `tiny` model, a WAV file, Redis and fake LLM and Home Assistant servers, then `status`.
9. End-to-end check: voice command → todo item + notification. **Done on the Mac** (2026-12-13): Atom Echo → HA pipeline "Home Concierge (Mac)" → `run` on the Mac → OpenCode Go (`deepseek-v4.1-flash`) → `todo.shopping_list` + iPhone notification; 4 commands, 4 tasks, no failures. Still to do in the LXC.
10. Uninstall the Home Assistant Whisper app (stopped on 2026-12-10). Optional: stop openWakeWord, because the satellite detects the wake word on the device.
11. Archive or remove `home-concierge-clj`.

## 19. Non-goals for the first version

- No spoken reply from Home Concierge (the satellite speaks only the conversation agent's reply).
- No wake-word detection and no VAD in Home Concierge.
- No streaming transcripts.
- No automatic retry or dead-letter queue.
- No web UI and no metrics endpoint.
- No ORM and no plugin framework.
