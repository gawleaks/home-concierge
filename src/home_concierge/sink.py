"""What `serve` does with each utterance after the reply to Home Assistant.

1. Save the audio as a WAV file.
2. Add the audio record and, when there is text, the transcription record.
3. Publish the transcription ID to the `transcriptions` stream for `extract`.
4. Delete the oldest audio files over the retention limits and mark their records.
"""

from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from home_concierge import audio_files, database
from home_concierge.config import AudioConfig
from home_concierge.wyoming_stt import CHANNELS, SAMPLE_RATE, SAMPLE_WIDTH, Utterance

SOURCE = "wyoming"
PROVIDER = "faster-whisper"


def record(
    utterance: Utterance,
    *,
    audio: AudioConfig,
    database_path: Path,
    model: str,
    publish: Callable[[int], None],
) -> None:
    """Store `utterance` and publish its transcription ID (see the module docstring).

    Args:
        model: STT model name, stored with the transcription.
        publish: Sends a transcription ID to the `transcriptions` stream.
    """
    path = audio_files.save_wav(
        audio.storage_dir,
        utterance.pcm,
        datetime.now(UTC),
        rate=SAMPLE_RATE,
        width=SAMPLE_WIDTH,
        channels=CHANNELS,
    )
    with closing(database.connect(database_path)) as connection, connection:
        audio_chunk_id = database.insert_audio_chunk(
            connection,
            source=SOURCE,
            file_path=path,
            duration_ms=utterance.duration_ms,
            sample_rate=SAMPLE_RATE,
            status="failed" if utterance.text is None else "transcribed",
            error=utterance.error,
        )
        transcription_id = (
            None
            if utterance.text is None
            else database.insert_transcription(
                connection,
                audio_chunk_id=audio_chunk_id,
                provider=PROVIDER,
                model=model,
                language=utterance.language,
                text=utterance.text,
            )
        )
    if transcription_id is not None:
        publish(transcription_id)

    deleted = audio_files.prune(audio.storage_dir, audio.retention)
    with closing(database.connect(database_path)) as connection, connection:
        database.mark_pruned(connection, deleted)
