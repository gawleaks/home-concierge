"""Wyoming speech-to-text server.

Home Assistant connects, streams the audio of one voice command and gets the
text back. After the reply, each utterance with text, or with a failed transcription,
goes to a sink for post-processing.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import override

import numpy as np
from faster_whisper import WhisperModel
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import AsrModel, AsrProgram, Attribution, Describe, Info
from wyoming.server import AsyncEventHandler, AsyncServer

_LOG = logging.getLogger(__name__)

# Whisper expects 16 kHz, 16-bit, mono PCM. The sink gets the audio in this format.
SAMPLE_RATE, SAMPLE_WIDTH, CHANNELS = 16_000, 2, 1

type Transcriber = Callable[[bytes, str], str]
"""Takes raw 16 kHz 16-bit mono PCM and a language code, returns the text."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Utterance:
    """One voice command after transcription.

    `text` is None when the transcription failed; `error` then says why.
    """

    pcm: bytes
    language: str
    text: str | None
    error: str | None = None

    @property
    def duration_ms(self) -> int:
        """Audio length, from the PCM size."""
        return len(self.pcm) * 1000 // (SAMPLE_RATE * SAMPLE_WIDTH * CHANNELS)


type UtteranceSink = Callable[[Utterance], None]
"""Post-processing of an utterance. Runs in a worker thread, after the reply."""


def _whisper_format_converter() -> AudioChunkConverter:
    """New converter to Whisper's input format. It keeps resampling state."""
    return AudioChunkConverter(rate=SAMPLE_RATE, width=SAMPLE_WIDTH, channels=CHANNELS)


class SttHandler(AsyncEventHandler):
    """Handles one Home Assistant connection: Describe, or one transcription."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        info: Info,
        transcribe: Transcriber,
        sink: UtteranceSink,
        language: str,
        lock: asyncio.Lock,
    ) -> None:
        """`lock` makes transcriptions run one at a time to keep CPU and RAM low."""
        super().__init__(reader, writer)
        self._info = info
        self._transcribe = transcribe
        self._sink = sink
        self._default_language = language
        self._language = language
        self._lock = lock
        self._audio = bytearray()
        self._converter = _whisper_format_converter()

    @override
    async def handle_event(self, event: Event) -> bool:
        """Return False to close the connection after the transcript is sent."""
        if Describe.is_type(event.type):
            await self.write_event(self._info.event())
        elif Transcribe.is_type(event.type):
            self._language = Transcribe.from_event(event).language or self._default_language
        elif AudioStart.is_type(event.type):
            self._audio.clear()
            self._converter = _whisper_format_converter()
        elif AudioChunk.is_type(event.type):
            self._audio += self._converter.convert(AudioChunk.from_event(event)).audio
        elif AudioStop.is_type(event.type):
            await self._finish()
            return False
        return True

    async def _finish(self) -> None:
        """Transcribe the collected audio, reply to the client, then call the sink.

        When the transcription fails, there is no reply: the client gets a closed
        connection and shows an STT error.
        """
        utterance = await self._transcribed(bytes(self._audio))
        if utterance.text is not None:
            await self.write_event(Transcript(text=utterance.text).event())
        if utterance.text != "":
            await self._sink_logging_errors(utterance)

    async def _transcribed(self, pcm: bytes) -> Utterance:
        """Transcribe `pcm`, one transcription at a time; a failure is kept in the result."""
        async with self._lock:
            try:
                text = await asyncio.to_thread(self._transcribe, pcm, self._language)
            except Exception as error:  # noqa: BLE001  # any failure becomes an STT error reply
                _LOG.exception("Transcription failed")
                return Utterance(pcm=pcm, language=self._language, text=None, error=repr(error))
        utterance = Utterance(pcm=pcm, language=self._language, text=text)
        _LOG.info("Transcript (%d ms, %s): %r", utterance.duration_ms, utterance.language, text)
        return utterance

    async def _sink_logging_errors(self, utterance: Utterance) -> None:
        """Call the sink. On failure, log the text with the error, so it is not lost."""
        try:
            await asyncio.to_thread(self._sink, utterance)
        except Exception:  # noqa: BLE001  # the reply is sent; only log the failure
            _LOG.exception("Sink failed for transcript %r", utterance.text)


def whisper_transcriber(model: WhisperModel, beam_size: int) -> Transcriber:
    """Wrap a loaded faster-whisper model as a Transcriber."""

    def transcribe(pcm: bytes, language: str) -> str:
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _ = model.transcribe(samples, language=language, beam_size=beam_size)
        return " ".join(segment.text.strip() for segment in segments).strip()

    return transcribe


def log_sink(utterance: Utterance) -> None:
    """Sink that does nothing more: the transcript is already logged."""


def describe(model_name: str, language: str) -> Info:
    """Build the Info reply that tells Home Assistant what this server offers."""
    attribution = Attribution(name="home-concierge", url="")
    return Info(
        asr=[
            AsrProgram(
                name="home-concierge-stt",
                description="faster-whisper STT for home-concierge",
                attribution=attribution,
                installed=True,
                version="0.1.0",
                models=[
                    AsrModel(
                        name=model_name,
                        description=f"faster-whisper {model_name}",
                        attribution=attribution,
                        installed=True,
                        version=None,
                        languages=[language],
                    )
                ],
            )
        ]
    )


async def run(
    uri: str,
    *,
    model: str,
    language: str,
    device: str = "cpu",
    compute_type: str = "int8",
    beam_size: int = 5,
    sink: UtteranceSink = log_sink,
) -> None:
    """Load the faster-whisper model and serve Wyoming STT on `uri` until stopped.

    Args:
        uri: Where to listen, for example "tcp://0.0.0.0:10300".
        model: faster-whisper model name (for example "small") or a local path.
        language: Language used when the client does not send one, e.g. "pl".
        device: "cpu" or "cuda".
        compute_type: CTranslate2 compute type, e.g. "int8" for CPU.
        beam_size: Whisper beam size; higher is more accurate and slower.
        sink: Receives each utterance with text or with a failed transcription.
    """
    _LOG.info("Loading model %s (%s, %s)", model, device, compute_type)
    whisper = WhisperModel(model, device=device, compute_type=compute_type)
    handler_factory = partial(
        SttHandler,
        info=describe(model, language),
        transcribe=whisper_transcriber(whisper, beam_size),
        sink=sink,
        language=language,
        lock=asyncio.Lock(),
    )
    _LOG.info("Listening on %s", uri)
    await AsyncServer.from_uri(uri).run(handler_factory)
