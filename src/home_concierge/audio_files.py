"""Audio files of the voice commands: WAV storage and retention.

File names are UTC timestamps, so name order is age order.
"""

import wave
from collections.abc import Sequence
from datetime import datetime
from itertools import accumulate
from pathlib import Path

from home_concierge.config import AudioRetention


def save_wav(
    directory: Path, pcm: bytes, received_at: datetime, *, rate: int, width: int, channels: int
) -> Path:
    """Write raw PCM as `<directory>/<UTC timestamp>.wav` and return the path.

    Args:
        received_at: Time in UTC; it gives the file name, e.g. `20261212T093015123456Z.wav`.
        rate, width, channels: PCM format, e.g. 16000 Hz, 2 bytes, 1 channel.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{received_at:%Y%m%dT%H%M%S%fZ}.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setframerate(rate)
        wav.setsampwidth(width)
        wav.setnchannels(channels)
        wav.writeframes(pcm)
    return path


def over_limit(files: Sequence[tuple[Path, int]], retention: AudioRetention) -> list[Path]:
    """Files to delete so that the newest files stay within both retention limits.

    Args:
        files: `(path, size in bytes)`, oldest first.
    """
    newest_first = files[::-1]
    totals = accumulate(size for _, size in newest_first)
    max_bytes = retention.max_total_mb * 1024 * 1024
    return [
        path
        for index, ((path, _), total) in enumerate(zip(newest_first, totals, strict=True))
        if index >= retention.max_files or total > max_bytes
    ]


def prune(directory: Path, retention: AudioRetention) -> list[Path]:
    """Delete the oldest WAV files over the retention limits; return the deleted paths."""
    files = [(path, path.stat().st_size) for path in sorted(directory.glob("*.wav"))]
    deleted = over_limit(files, retention)
    for path in deleted:
        path.unlink(missing_ok=True)  # another sink can delete it at the same time
    return deleted
