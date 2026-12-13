"""Command-line entry point: `home-concierge <command>`."""

import asyncio
import dataclasses
import logging
import os
import threading
from collections.abc import Callable, Coroutine, Mapping
from functools import partial
from pathlib import Path
from typing import Annotated

import typer

from home_concierge import config, database, messages, sink, status, wyoming_stt
from home_concierge import dispatch as dispatch_worker
from home_concierge.extraction import worker as extract_worker
from home_concierge.extraction.providers.provider import ProviderError
from home_concierge.json_http import HttpError

app = typer.Typer(no_args_is_help=True)


@app.callback()
def main(
    ctx: typer.Context,
    config_path: Annotated[
        Path,
        typer.Option(
            "--config",
            envvar=config.PATH_ENV_VAR,
            help="Config file. Each environment has its own.",
        ),
    ] = config.DEFAULT_PATH,
    debug: Annotated[bool, typer.Option(help="Log at DEBUG level.")] = False,
) -> None:
    """Home Concierge: voice commands from Home Assistant to tasks."""
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO)
    ctx.obj = config_path


def _load_config(ctx: typer.Context) -> config.Config:
    """Load the config given to `main`; exit with a clear message when it is not valid."""
    try:
        return config.load(ctx.obj)
    except config.ConfigError as error:
        typer.echo(f"Config error: {error}", err=True)
        raise typer.Exit(1) from None


@app.command()
def serve(
    ctx: typer.Context,
    uri: Annotated[str | None, typer.Option(help="Where to listen.")] = None,
    model: Annotated[str | None, typer.Option(help="faster-whisper model name or path.")] = None,
    language: Annotated[str | None, typer.Option(help="Default language code.")] = None,
    device: Annotated[str | None, typer.Option(help="cpu or cuda.")] = None,
    compute_type: Annotated[str | None, typer.Option(help="CTranslate2 compute type.")] = None,
    beam_size: Annotated[int | None, typer.Option(help="Whisper beam size.")] = None,
) -> None:
    """Run the Wyoming speech-to-text server for Home Assistant.

    Options override the values in the stt section of the config file. After each reply,
    the audio and transcript are stored and the transcription ID goes to Redis.
    """
    overrides = {
        "uri": uri,
        "model": model,
        "language": language,
        "device": device,
        "compute_type": compute_type,
        "beam_size": beam_size,
    }
    loaded = _load_config(ctx)
    stt = dataclasses.replace(loaded.stt, **{k: v for k, v in overrides.items() if v is not None})
    asyncio.run(_stt_server(loaded, stt))


def _stt_server(loaded: config.Config, stt: config.SttConfig) -> Coroutine[None, None, None]:
    """The STT server with the sink that stores each utterance and publishes it."""
    record = partial(
        sink.record,
        audio=loaded.audio,
        database_path=loaded.database.path,
        model=stt.model,
        publish=partial(messages.publish, messages.connect(loaded.redis), messages.TRANSCRIPTIONS),
    )
    return wyoming_stt.run(
        stt.uri,
        model=stt.model,
        language=stt.language,
        device=stt.device,
        compute_type=stt.compute_type,
        beam_size=stt.beam_size,
        sink=record,
    )


@app.command()
def migrate(ctx: typer.Context) -> None:
    """Apply the SQL migrations that are not applied yet."""
    path = _load_config(ctx).database.path
    applied = database.migrate(database.connect(path))
    typer.echo("\n".join(f"Applied {name}" for name in applied) or f"{path} is up to date.")


@app.command()
def extract(ctx: typer.Context) -> None:
    """Run the extract worker: transcriptions -> LLM -> tasks."""
    loaded = _load_config(ctx)
    try:
        extract_worker.run(loaded, os.environ)
    except ProviderError as error:
        typer.echo(f"LLM provider error: {error}", err=True)
        raise typer.Exit(1) from None


@app.command()
def dispatch(ctx: typer.Context) -> None:
    """Run the dispatch worker: tasks -> todo item and notification in Home Assistant."""
    loaded = _load_config(ctx)
    try:
        dispatch_worker.run(loaded, os.environ)
    except HttpError as error:
        typer.echo(f"Home Assistant error: {error}", err=True)
        raise typer.Exit(1) from None


@app.command()
def run(ctx: typer.Context) -> None:
    """Run serve, extract and dispatch in one process.

    The workers run in threads. When one of them stops, the whole process stops.
    """
    loaded = _load_config(ctx)
    try:
        asyncio.run(_run_all(loaded, os.environ))
    except (ProviderError, HttpError) as error:
        typer.echo(f"Startup error: {error}", err=True)
        raise typer.Exit(1) from None


async def _run_all(loaded: config.Config, env: Mapping[str, str]) -> None:
    """Start the workers in daemon threads, serve STT, and stop at the first failure."""
    loop = asyncio.get_running_loop()
    stopped: asyncio.Future[BaseException] = loop.create_future()

    def report_stop(error: BaseException) -> None:
        if not stopped.done():
            stopped.set_result(error)

    def thread_body(worker: Callable[[config.Config, Mapping[str, str]], None]) -> None:
        try:
            worker(loaded, env)
            error: BaseException = RuntimeError(f"{worker.__module__} stopped")
        except BaseException as raised:  # noqa: BLE001  # passed to the main thread
            error = raised
        loop.call_soon_threadsafe(report_stop, error)

    for name, worker in (("extract", extract_worker.run), ("dispatch", dispatch_worker.run)):
        threading.Thread(target=thread_body, args=(worker,), name=name, daemon=True).start()
    server = asyncio.ensure_future(_stt_server(loaded, loaded.stt))
    done, _ = await asyncio.wait([server, stopped], return_when=asyncio.FIRST_COMPLETED)
    if stopped in done:
        server.cancel()
        raise stopped.result()
    server.result()


@app.command(name="status")
def status_command(ctx: typer.Context) -> None:
    """Check config, SQLite, Redis, the LLM provider and Home Assistant; exit 1 on a failure."""
    results = status.checks(_load_config(ctx), ctx.obj, os.environ)
    typer.echo(status.report(results))
    if not all(check.ok for check in results):
        raise typer.Exit(1)
