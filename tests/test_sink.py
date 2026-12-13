import sqlite3
from contextlib import closing
from pathlib import Path

from home_concierge import database, sink
from home_concierge.config import AudioConfig, AudioRetention
from home_concierge.wyoming_stt import Utterance

PCM = bytes(16_000)  # 0.5 s of 16 kHz 16-bit mono


def _record(
    tmp_path: Path, utterance: Utterance, published: list[int], max_files: int = 10
) -> None:
    sink.record(
        utterance,
        audio=AudioConfig(tmp_path / "audio", AudioRetention(max_files=max_files)),
        database_path=tmp_path / "home.db",
        model="small",
        publish=published.append,
    )


def _rows(tmp_path: Path, sql: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(tmp_path / "home.db")) as connection:
        return [tuple(row) for row in connection.execute(sql)]


def _migrated(tmp_path: Path) -> Path:
    with closing(database.connect(tmp_path / "home.db")) as connection:
        database.migrate(connection)
    return tmp_path


def test_transcript_is_stored_and_published(tmp_path: Path) -> None:
    published: list[int] = []

    _record(_migrated(tmp_path), Utterance(pcm=PCM, language="pl", text="kup mleko"), published)

    [(audio_id, file_path, duration_ms, status)] = _rows(
        tmp_path, "SELECT id, file_path, duration_ms, status FROM audio_chunks"
    )
    assert (duration_ms, status) == (500, "transcribed")
    assert Path(str(file_path)).is_file()
    assert _rows(
        tmp_path, "SELECT id, audio_chunk_id, provider, model, language, text FROM transcriptions"
    ) == [(1, audio_id, "faster-whisper", "small", "pl", "kup mleko")]
    assert published == [1]


def test_failed_transcription_is_stored_but_not_published(tmp_path: Path) -> None:
    published: list[int] = []
    failed = Utterance(pcm=PCM, language="pl", text=None, error="RuntimeError('x')")

    _record(_migrated(tmp_path), failed, published)

    assert _rows(tmp_path, "SELECT status, error FROM audio_chunks") == [
        ("failed", "RuntimeError('x')")
    ]
    assert _rows(tmp_path, "SELECT * FROM transcriptions") == []
    assert published == []


def test_old_audio_is_pruned_and_records_marked(tmp_path: Path) -> None:
    published: list[int] = []
    utterance = Utterance(pcm=PCM, language="pl", text="kup mleko")

    for _ in range(3):
        _record(_migrated(tmp_path), utterance, published, max_files=2)

    assert _rows(tmp_path, "SELECT id, status FROM audio_chunks ORDER BY id") == [
        (1, "pruned"),
        (2, "transcribed"),
        (3, "transcribed"),
    ]
    assert len(list((tmp_path / "audio").glob("*.wav"))) == 2
    assert published == [1, 2, 3]
