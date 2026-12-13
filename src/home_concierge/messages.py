"""Redis stream messages between the workers.

A message carries only the ID of a SQLite record; the record holds the data. Each stream
names its one field here, so producers and consumers cannot disagree on it.

    serve   --transcriptions {"transcription_id": "7"}-->  extract
    extract --tasks          {"task_id": "12"}---------->  dispatch
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import cast

import redis

from home_concierge.config import RedisConfig

_LOG = logging.getLogger(__name__)


class MessageError(ValueError):
    """A message is not valid. Log it and acknowledge it, so it cannot block the stream."""


@dataclass(frozen=True, slots=True)
class Stream:
    """A Redis stream and the message field that holds the record ID."""

    name: str
    id_field: str


TRANSCRIPTIONS = Stream("transcriptions", "transcription_id")
TASKS = Stream("tasks", "task_id")


def encode(stream: Stream, record_id: int) -> dict[str, str]:
    """Message fields for `XADD`, e.g. `{"transcription_id": "7"}`."""
    return {stream.id_field: str(record_id)}


def decode(stream: Stream, fields: Mapping[str, str]) -> int:
    """Record ID from message fields read with `XREADGROUP` (`decode_responses=True`).

    Other fields are ignored, so a producer can add fields before the consumer reads them.

    Raises:
        MessageError: the ID field is missing or is not a positive integer.
    """
    value = fields.get(stream.id_field)
    if value is None:
        raise MessageError(f"{stream.name}: no {stream.id_field} in {dict(fields)}")
    if not (value.isascii() and value.isdecimal() and int(value) > 0):
        raise MessageError(f"{stream.name}: {stream.id_field} is not a record ID: {value!r}")
    return int(value)


def connect(config: RedisConfig) -> redis.Redis:
    """Redis client that returns `str`, as `decode` and `consume` expect."""
    # redis-py 8 sets socket_timeout=5 s by default, the same as the `consume` block time:
    # an empty XREADGROUP BLOCK then times out the socket. Keep the timeout above block_ms.
    return redis.Redis(
        host=config.host, port=config.port, db=config.db, decode_responses=True, socket_timeout=30
    )


def publish(client: redis.Redis, stream: Stream, record_id: int) -> None:
    """Add a message with `record_id` to `stream`."""
    client.xadd(stream.name, encode(stream, record_id))  # pyright: ignore[reportArgumentType]  # redis-py types fields too narrowly


def consume(
    client: redis.Redis,
    stream: Stream,
    group: str,
    handle: Callable[[int], None],
    *,
    block_ms: int = 5000,
    stop: Callable[[], bool] = lambda: False,
) -> None:
    """Give each record ID from `stream` to `handle`; `group` names the group and consumer.

    Messages that this consumer read before a restart and did not acknowledge come first.
    A message is acknowledged after `handle` returns, and also when it is not valid.
    When `handle` raises, the message stays pending and is tried again after a restart.

    Args:
        stop: Checked after each read; the default reads until the process is stopped.
    """
    try:
        client.xgroup_create(stream.name, group, id="0", mkstream=True)
    except redis.ResponseError as error:
        if "BUSYGROUP" not in str(error):
            raise
    _read_and_handle(client, stream, group, handle, start="0", block_ms=None)
    while True:
        _read_and_handle(client, stream, group, handle, start=">", block_ms=block_ms)
        if stop():
            return


def _read_and_handle(
    client: redis.Redis,
    stream: Stream,
    group: str,
    handle: Callable[[int], None],
    *,
    start: str,
    block_ms: int | None,
) -> None:
    """Read pending (`start="0"`) or new (`">"`) messages and handle them one by one."""
    # The sync client with decode_responses=True returns this; redis-py types it loosely.
    reply = cast(
        list[tuple[str, list[tuple[str, dict[str, str] | None]]]] | None,
        client.xreadgroup(group, group, {stream.name: start}, block=block_ms),
    )
    for _, entries in reply or []:
        for message_id, fields in entries:
            try:
                handle(decode(stream, fields or {}))
            except MessageError as error:
                _LOG.error("Invalid message %s, acknowledged: %s", message_id, error)
            except Exception:  # noqa: BLE001  # keep consuming; the message stays pending
                _LOG.exception("Message %s failed, left pending", message_id)
                continue
            client.xack(stream.name, group, message_id)
