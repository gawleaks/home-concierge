import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path

from home_concierge import audio_files
from home_concierge.config import AudioRetention

MB = 1024 * 1024


def test_over_limit_keeps_newest_within_both_limits() -> None:
    files = [(Path(name), MB) for name in ("1", "2", "3", "4")]  # oldest first

    assert audio_files.over_limit(files, AudioRetention(max_files=3, max_total_mb=10)) == [
        Path("1")
    ]
    assert audio_files.over_limit(files, AudioRetention(max_files=10, max_total_mb=2)) == [
        Path("2"),
        Path("1"),
    ]
    assert audio_files.over_limit(files, AudioRetention(max_files=10, max_total_mb=10)) == []


def test_save_then_prune_deletes_oldest(tmp_path: Path) -> None:
    start = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
    paths = [
        audio_files.save_wav(
            tmp_path, bytes(3200), start + timedelta(seconds=i), rate=16_000, width=2, channels=1
        )
        for i in range(3)
    ]

    deleted = audio_files.prune(tmp_path, AudioRetention(max_files=2, max_total_mb=10))

    assert deleted == [paths[0]]
    assert sorted(tmp_path.glob("*.wav")) == paths[1:]
    with wave.open(str(paths[1])) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getnframes()) == (16_000, 1, 1600)
