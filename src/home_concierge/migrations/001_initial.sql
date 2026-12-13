-- Pipeline records. Timestamps are ISO-8601 UTC text.

CREATE TABLE audio_chunks (
    id          INTEGER PRIMARY KEY,
    source      TEXT    NOT NULL,
    file_path   TEXT    NOT NULL,
    duration_ms INTEGER NOT NULL,
    sample_rate INTEGER NOT NULL,
    received_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    status      TEXT    NOT NULL DEFAULT 'received'
                CHECK (status IN ('received', 'transcribed', 'failed', 'pruned')),
    error       TEXT
) STRICT;

CREATE TABLE transcriptions (
    id             INTEGER PRIMARY KEY,
    audio_chunk_id INTEGER NOT NULL REFERENCES audio_chunks (id),
    provider       TEXT    NOT NULL,
    model          TEXT    NOT NULL,
    language       TEXT    NOT NULL,
    text           TEXT    NOT NULL,
    created_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    status         TEXT    NOT NULL DEFAULT 'transcribed'
                   CHECK (status IN ('transcribed', 'extracted', 'no_tasks', 'failed')),
    error          TEXT
) STRICT;

CREATE TABLE tasks (
    id               INTEGER PRIMARY KEY,
    transcription_id INTEGER NOT NULL REFERENCES transcriptions (id),
    text             TEXT    NOT NULL,
    due_date         TEXT,  -- YYYY-MM-DD
    status           TEXT    NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'dispatched', 'failed')),
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE TABLE dispatch_attempts (
    id         INTEGER PRIMARY KEY,
    task_id    INTEGER NOT NULL REFERENCES tasks (id),
    action     TEXT    NOT NULL CHECK (action IN ('todo', 'notify')),
    target     TEXT    NOT NULL,  -- entity ID
    status     TEXT    NOT NULL CHECK (status IN ('succeeded', 'failed')),
    error      TEXT,
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE INDEX transcriptions_audio_chunk_id ON transcriptions (audio_chunk_id);
CREATE INDEX tasks_transcription_id ON tasks (transcription_id);
CREATE INDEX dispatch_attempts_task_id ON dispatch_attempts (task_id);
