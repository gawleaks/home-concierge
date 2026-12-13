# Home Concierge

Home Assistant voice commands to tasks. The legacy Clojure/Python code is in `home-concierge-clj/`.

## Run

```bash
uv sync
cp config.example.toml config.toml   # then change it for this environment
uv run --env-file .env home-concierge migrate   # create or update the SQLite database
uv run --env-file .env home-concierge serve
uv run --env-file .env home-concierge extract   # in a second terminal
uv run --env-file .env home-concierge dispatch  # in a third terminal
# or all three in one process:
uv run --env-file .env home-concierge run
uv run --env-file .env home-concierge status    # check each part, show recent failures
```

Config file: `--config`, then `HOME_CONCIERGE_CONFIG`, then `./config.toml`. Secrets go in
environment variables (here `.env`, not in git); the config file gives only their names.
Command options such as `serve --model base` override the config values.

`serve` runs a Wyoming speech-to-text server. It needs Redis and a migrated database: after each
reply it saves the audio, stores the transcript in SQLite and publishes its ID to the Redis
`transcriptions` stream. In Home Assistant, add the Wyoming Protocol
integration with this host and port, and select its STT entity in the Assist pipeline.

`extract` reads the `transcriptions` stream, asks the LLM (`[llm]` in the config) for the tasks,
stores them and publishes their IDs to the `tasks` stream. It notifies Home Assistant when no
task is found or the extraction fails.

`dispatch` reads the `tasks` stream, adds each task to the todo list in Home Assistant and sends
a notification with the result.

## Development

```bash
uv run pytest
uv run ruff format .
uv run ruff check .
uv run pyright
```
