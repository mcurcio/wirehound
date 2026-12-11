"""Reading a page in a process of its own.

A page's author chooses what its parser has to do: deep nesting costs time and memory that grow with its square, and the
parsers are C code. A thread cannot be stopped and would hold up every other fetch, so each page gets a process with a
bound on its time, its memory and the size of its answer, and whose crash is an outcome like any other.

What such a process answers is as untrusted as the page: it is data (JSON, checked against the type asked for), never
objects to unpickle."""

import asyncio
import logging
import math
import multiprocessing
import os
import resource
import sys
import threading
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from multiprocessing.connection import Connection
from typing import Final, Literal, final

from prometheus_client import Counter
from pydantic import TypeAdapter, ValidationError

from contracts.ids import Url
from contracts.internal.fetch import Unparseable
from fetcher.domain.limits import FetchLimits
from fetcher.ports import Page
from primitives.errors import Unavailable
from primitives.result import Err, Ok, Result

_LOG: Final = logging.getLogger(__name__)

_GIVEN_UP: Final = Counter("fetcher_pages_given_up", "Pages whose reader gave no usable answer, by why", ["why"])
"""Each is ``unparseable`` to the caller too; this tells a page that was too much from one of another shape."""

type _Why = Literal["too-long", "too-much", "died", "raised"]
"""It took longer than the limit; its answer was larger than a page may be; it ended, or was ended, without one; it
raised."""

_PROCESSES: Final = multiprocessing.get_context("forkserver")
# Forked from a process that already holds the parsers and nothing else, so each starts in milliseconds and with none
# of the app's connections.
_PROCESSES.set_forkserver_preload(["__main__", "fetcher.adapters.parsers", __name__])

# An answer's first byte; the rest is the value's JSON, nothing, or the place of the error.
_READ: Final = b"+"
_REFUSED: Final = b"-"
_RAISED: Final = b"!"

_PIECE: Final = 64 * 1024
_LONGEST_PLACE: Final = 300


def where(error: BaseException) -> str:
    """An exception's type and place for a log, never its message: that can hold the page's text or a private URL."""
    frames = traceback.extract_tb(error.__traceback__)
    return f"{type(error).__name__} at {frames[-1].filename}:{frames[-1].lineno}" if frames else type(error).__name__


@final
class SeparateProcess:
    """Satisfies ``fetcher.ports.Isolation``. At most ``at_once`` pages are read at a time, each within ``limits``; the
    others wait for their turn here, in threads nothing else uses."""

    def __init__(self, *, limits: FetchLimits, at_once: int) -> None:
        self._limits = limits
        self._turns = ThreadPoolExecutor(max_workers=at_once, thread_name_prefix="page")
        self._starting_or_ending = threading.Lock()
        """Starting a process also asks after every other one (``multiprocessing.process._cleanup``). Beside the end of
        one, it can take that one's exit status, or read from a pipe that is another's by now and kill what it finds
        there: a good page's process, or this app."""

    async def start(self) -> None:
        """Read nothing once, so that a machine where no process can be started stops the app's start."""
        if await self.run(_nothing, Page(final_url=Url("about:blank"), content_type="", body=b""), str) != Ok(""):
            raise Unavailable("page process")

    def close(self) -> None:
        self._turns.shutdown(cancel_futures=True)

    async def run[T](
        self, read: Callable[[Page], Result[T, Unparseable]], page: Page, answer: type[T]
    ) -> Result[T, Unparseable]:
        try:
            return await asyncio.get_running_loop().run_in_executor(self._turns, self._run, read, page, answer)
        except Exception as error:
            # All a page can cause is an outcome by now: what is left is this machine's (no process, no temporary
            # directory), and the next page would fare the same.
            _LOG.error("no page can be read: %s", where(error))
            raise Unavailable("page process") from error

    def _run[T](
        self, read: Callable[[Page], Result[T, Unparseable]], page: Page, answer: type[T]
    ) -> Result[T, Unparseable]:
        answers, answering = _PROCESSES.Pipe(duplex=False)
        with answers:
            with answering:
                process = _PROCESSES.Process(
                    target=_answer, args=(answering, read, page, answer, self._limits), daemon=True
                )
                with self._starting_or_ending:
                    process.start()
            try:
                said = self._received(answers)
            finally:
                with self._starting_or_ending:
                    process.kill()
                    process.join()
                    process.close()
        if isinstance(said, str):
            return _given_up(said)
        kind, rest = said[:1], said[1:]
        if kind == _READ:
            try:
                return Ok(TypeAdapter(answer).validate_json(rest))
            except ValidationError:  # cut short, or written by something that took the process over
                return _given_up("died")
        if kind == _REFUSED:
            return Err(Unparseable())
        if kind == _RAISED:
            return _given_up("raised", rest[:_LONGEST_PLACE].decode(errors="replace"))
        return _given_up("died")

    def _received(self, answers: Connection) -> bytes | _Why:
        """Everything the process wrote until it closed its end. The limits hold for the whole answer, however it
        comes."""
        received = bytearray()
        until = time.monotonic() + self._limits.parse_seconds
        while (left := until - time.monotonic()) > 0 and answers.poll(left):
            piece = os.read(answers.fileno(), _PIECE)
            if not piece:
                return bytes(received)
            received += piece
            if len(received) > self._limits.max_bytes:
                return "too-much"
        return "too-long"


def _given_up(why: _Why, place: str = "") -> Err[Unparseable]:
    _GIVEN_UP.labels(why).inc()
    _LOG.warning("a page was given up, its reader: %s %r", why, place)
    return Err(Unparseable())


def _nothing(_: Page) -> Result[str, Unparseable]:
    return Ok("")


def _answer[T](
    answering: Connection,
    read: Callable[[Page], Result[T, Unparseable]],
    page: Page,
    answer: type[T],
    limits: FetchLimits,
) -> None:
    """The process's whole work."""
    logging.disable()  # what a parser's library has to say can hold the page's text or its address
    # It may start no process, which would outlive it.
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
    # It ends by itself, a little after the time it has, when nobody is left to end it: the process that starts the
    # readers can be killed, and then it is not known any more which of them still run.
    seconds = math.ceil(limits.parse_seconds) + 1
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    if sys.platform == "linux":  # the one that holds a process to it; macOS refuses the call
        resource.setrlimit(resource.RLIMIT_DATA, (limits.parse_memory_bytes, limits.parse_memory_bytes))
    said = _RAISED  # also for a reader that answers neither, which its type rules out and a bug does not
    try:
        match read(page):
            case Ok(value=value):
                said = _READ + TypeAdapter(answer).dump_json(value)
            case Err():
                said = _REFUSED
    except Exception as error:
        said = _RAISED + where(error).encode()
    with answering, open(answering.fileno(), "wb", closefd=False) as pipe:
        pipe.write(said)
