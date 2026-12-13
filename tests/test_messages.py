import fakeredis
import pytest

from home_concierge import messages
from home_concierge.messages import TASKS, TRANSCRIPTIONS, MessageError


@pytest.mark.parametrize("stream", [TRANSCRIPTIONS, TASKS])
def test_record_id_round_trips(stream: messages.Stream) -> None:
    fields = messages.encode(stream, 7)

    assert fields == {stream.id_field: "7"}
    assert messages.decode(stream, fields) == 7


def test_extra_fields_are_ignored() -> None:
    assert messages.decode(TASKS, {"task_id": "12", "source": "test"}) == 12


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"transcription_id": "12"},  # field of the other stream
        {"task_id": ""},
        {"task_id": "abc"},
        {"task_id": "-1"},
        {"task_id": "0"},
        {"task_id": "1.5"},
        {"task_id": "١٢"},  # Arabic-Indic digits: isdecimal() alone accepts them
    ],
)
def test_invalid_message_is_rejected(fields: dict[str, str]) -> None:
    with pytest.raises(MessageError, match="tasks"):
        messages.decode(TASKS, fields)


def test_consume_handles_pending_then_new_and_acknowledges() -> None:
    client = fakeredis.FakeRedis(decode_responses=True)
    stream = messages.TRANSCRIPTIONS
    handled: list[int] = []
    messages.publish(client, stream, 1)
    client.xgroup_create(stream.name, "extract", id="0")
    client.xreadgroup("extract", "extract", {stream.name: ">"})  # read before a "restart"
    messages.publish(client, stream, 2)
    client.xadd(stream.name, {"wrong": "x"})

    def handle(record_id: int) -> None:
        if record_id == 2:
            handled.append(record_id)
            raise RuntimeError("database locked")
        handled.append(record_id)

    messages.consume(client, stream, "extract", handle, block_ms=1, stop=lambda: True)

    assert handled == [1, 2]
    pending = client.xpending(stream.name, "extract")
    assert pending["pending"] == 1  # only the failed message 2 stays pending
