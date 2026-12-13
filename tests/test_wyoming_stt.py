import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from typing import cast

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.event import Event
from wyoming.info import Describe, Info
from wyoming.server import AsyncTcpServer

from home_concierge import wyoming_stt as stt

# 0.5 s of 16 kHz stereo silence; the server must convert it to mono.
STEREO = AudioChunk(rate=16_000, width=2, channels=2, audio=bytes(16_000 * 2 * 2 // 2))


async def _read(client: AsyncTcpClient) -> Event | None:
    return await client.read_event()


def _with_server(
    transcribe: stt.Transcriber,
    sink: stt.UtteranceSink,
    scenario: Callable[[int], Awaitable[None]],
) -> None:
    """Run `scenario(port)` against an STT server on a free local port."""

    async def main() -> None:
        server = AsyncTcpServer("127.0.0.1", 0)
        await server.start(
            partial(
                stt.SttHandler,
                info=stt.describe("tiny", "pl"),
                transcribe=transcribe,
                sink=sink,
                language="pl",
                lock=asyncio.Lock(),
            )
        )
        # start() sets _server to an asyncio.Server; port 0 picks a free port.
        listener = cast(asyncio.Server, server._server)
        try:
            await scenario(listener.sockets[0].getsockname()[1])
        finally:
            await server.stop()

    asyncio.run(main())


async def _transcribe_stereo(port: int, language: str) -> Event | None:
    """Send one voice command like Home Assistant does; return the reply or None."""
    async with AsyncTcpClient("127.0.0.1", port) as client:
        await client.write_event(Transcribe(language=language).event())
        await client.write_event(AudioStart(rate=16_000, width=2, channels=2).event())
        await client.write_event(STEREO.event())
        await client.write_event(AudioStop().event())
        return await _read(client)


def test_describe_then_transcribe() -> None:
    """HA flow: Describe, then Transcribe + audio -> Transcript and a sink call."""
    calls: dict[str, object] = {}
    utterances: list[stt.Utterance] = []

    def fake_transcribe(pcm: bytes, language: str) -> str:
        calls["pcm_len"], calls["language"] = len(pcm), language
        return "kup mleko"

    async def scenario(port: int) -> None:
        async with AsyncTcpClient("127.0.0.1", port) as client:
            await client.write_event(Describe().event())
            reply = await _read(client)
            assert reply is not None
            assert Info.from_event(reply).asr[0].models[0].languages == ["pl"]

        reply = await _transcribe_stereo(port, "en")
        assert reply is not None
        assert Transcript.from_event(reply).text == "kup mleko"

    _with_server(fake_transcribe, utterances.append, scenario)

    assert calls == {"pcm_len": 16_000, "language": "en"}  # 0.5 s mono 16-bit
    [utterance] = utterances
    assert (utterance.text, utterance.language, utterance.duration_ms) == ("kup mleko", "en", 500)


def test_failed_transcription_closes_without_reply_and_goes_to_sink() -> None:
    utterances: list[stt.Utterance] = []

    def broken_transcribe(pcm: bytes, language: str) -> str:
        raise RuntimeError("model crashed")

    async def scenario(port: int) -> None:
        assert await _transcribe_stereo(port, "pl") is None

    _with_server(broken_transcribe, utterances.append, scenario)

    [utterance] = utterances
    assert utterance.text is None
    assert utterance.error is not None
    assert "model crashed" in utterance.error


def test_empty_transcript_is_not_sent_to_sink() -> None:
    utterances: list[stt.Utterance] = []

    async def scenario(port: int) -> None:
        reply = await _transcribe_stereo(port, "pl")
        assert reply is not None
        assert Transcript.from_event(reply).text == ""

    _with_server(lambda pcm, language: "", utterances.append, scenario)

    assert utterances == []


def test_sink_failure_does_not_change_the_reply() -> None:
    def broken_sink(utterance: stt.Utterance) -> None:
        raise OSError("disk full")

    async def scenario(port: int) -> None:
        reply = await _transcribe_stereo(port, "pl")
        assert reply is not None
        assert Transcript.from_event(reply).text == "kup mleko"

    _with_server(lambda pcm, language: "kup mleko", broken_sink, scenario)
