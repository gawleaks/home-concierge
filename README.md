# Home Concierge

Home Assistant voice commands converted into To-do tasks and reminders.

## How it works

![Voice command flow: Atom Echo, Home Assistant, serve (speech to text), extract with the LLM, dispatch, back to Home Assistant, then iPhone](./docs/voice-flow.svg)

Check [system architecture overview](./docs/system-architecture.md) for some text and visuals.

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

## Install in the LXC

The steps are for a Debian 13 LXC on Proxmox. Run them as `root` in the LXC. The service runs
`home-concierge run` (STT server, `extract` and `dispatch` in one process) as the user
`home-concierge`.

| What | Where |
|------|-------|
| Code and `.venv` | `/opt/home-concierge` |
| SQLite, audio, Whisper model, uv Python | `/var/lib/home-concierge` (home of the user) |
| Config | `/etc/home-concierge/config.toml` |
| Secrets | `/etc/home-concierge/env` (mode `600`) |
| Service | `/etc/systemd/system/home-concierge.service`, from `deploy/` |

1. Install the system packages and uv:

   ```bash
   apt update && apt install -y git curl ca-certificates redis-server
   systemctl enable --now redis-server
   curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
   ```

   uv installs Python 3.14 itself (from `.python-version`). faster-whisper needs no ffmpeg.

2. Add the user and get the code. The GitHub repository is public, so `git clone` and
   `git pull` need no key.

   ```bash
   useradd --system --create-home --home-dir /var/lib/home-concierge --shell /usr/sbin/nologin home-concierge
   git clone https://github.com/gawleaks/home-concierge.git /opt/home-concierge
   chown -R home-concierge: /opt/home-concierge
   cd /opt/home-concierge && runuser -u home-concierge -- uv sync --frozen --no-dev
   ```

3. Write the config and the secrets:

   ```bash
   mkdir -p /etc/home-concierge
   cp /opt/home-concierge/config.example.toml /etc/home-concierge/config.toml
   install -m 600 /dev/null /etc/home-concierge/env
   ```

   In `config.toml`, use the LXC values from the comments: `database.path`
   `/var/lib/home-concierge/home-concierge.db` and `audio.storage_dir`
   `/var/lib/home-concierge/audio`. In `env`, put one `NAME=value` line for each `*_env` key,
   for example `HOME_ASSISTANT_TOKEN=...` and `OPENCODE_API_KEY=...`.

4. Install and start the service:

   ```bash
   cp /opt/home-concierge/deploy/home-concierge.service /etc/systemd/system/
   systemctl daemon-reload
   systemctl enable --now home-concierge
   journalctl -u home-concierge -f
   ```

   The service applies the database migrations before each start. The first start downloads
   the Whisper model, so the STT server is ready only after some minutes.

5. Check each part. Run commands as the service user with `systemd-run`: a command that runs
   as `root` can make SQLite files that the service cannot write.

   ```bash
   systemd-run --pipe --wait -p User=home-concierge -p EnvironmentFile=/etc/home-concierge/env \
     -p Environment=HOME_CONCIERGE_CONFIG=/etc/home-concierge/config.toml \
     /opt/home-concierge/.venv/bin/home-concierge status
   ```

6. In Home Assistant, set the Wyoming Protocol integration of Home Concierge to the LXC IP
   address and port 10300, and select its STT entity in the Assist pipeline.

### Update

```bash
cd /opt/home-concierge
runuser -u home-concierge -- git pull
runuser -u home-concierge -- uv sync --frozen --no-dev
systemctl restart home-concierge
```

When `deploy/home-concierge.service` changed, copy it again and run `systemctl daemon-reload`
before the restart. When `config.example.toml` has new keys that you want, add them to
`/etc/home-concierge/config.toml`.

## Development

```bash
uv run pytest
uv run ruff format .
uv run ruff check .
uv run pyright
```
