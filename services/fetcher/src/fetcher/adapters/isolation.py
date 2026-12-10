"""Reading a page in a process of its own.

A page's author chooses what its parser has to do: deep nesting costs time that grows with its square, and the parsers
are C code. A thread cannot be stopped and would hold up every other fetch, so each page gets a process that is killed
at the limit, and whose crash is an outcome like any other."""

import asyncio
import logging
import multiprocessing
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection
from typing import Final, final

from contracts.internal.fetch import Unparseable
from fetcher.ports import Page
from primitives.result import Err, Result

_LOG: Final = logging.getLogger(__name__)

_PROCESSES: Final = multiprocessing.get_context("forkserver")
# Forked from a process that already holds the parsers and nothing else, so each starts in milliseconds and with none
# of the app's connections.
_PROCESSES.set_forkserver_preload(["__main__", "fetcher.adapters.parsers"])


def where(error: BaseException) -> str:
    """An exception's type and place for a log, never its message: that can hold the page's text or a private URL."""
    frames = traceback.extract_tb(error.__traceback__)
    return f"{type(error).__name__} at {frames[-1].filename}:{frames[-1].lineno}" if frames else type(error).__name__


@final
@dataclass(frozen=True, slots=True)
class _Broke:
    """The parser raised."""

    where: str


@final
class SeparateProcess:
    """Satisfies ``fetcher.ports.Isolation``."""

    def __init__(self, *, seconds: float) -> None:
        self._seconds = seconds

    async def run[T](self, read: Callable[[Page], Result[T, Unparseable]], page: Page) -> Result[T, Unparseable]:
        """``read`` has to be importable by name, as a module's function or a method of a plain object is."""
        return await asyncio.to_thread(self._run, read, page)

    def _run[T](self, read: Callable[[Page], Result[T, Unparseable]], page: Page) -> Result[T, Unparseable]:
        answers, answer = _PROCESSES.Pipe(duplex=False)
        with answers:
            with answer:
                process = _PROCESSES.Process(target=_answer, args=(answer, read, page), daemon=True)
                process.start()
            try:
                if not answers.poll(self._seconds):
                    _LOG.warning("a page was not read within %s s", self._seconds)
                    return Err(Unparseable())
                outcome: Result[T, Unparseable] | _Broke = answers.recv()
            except EOFError:
                _LOG.warning("the process reading a page died")
                return Err(Unparseable())
            finally:
                process.kill()
                process.join()
                process.close()
        if isinstance(outcome, _Broke):
            _LOG.warning("a page's parser broke: %s", outcome.where)
            return Err(Unparseable())
        return outcome


def _answer[T](answer: Connection, read: Callable[[Page], Result[T, Unparseable]], page: Page) -> None:
    """The process's whole work."""
    try:
        outcome: Result[T, Unparseable] | _Broke = read(page)
    except Exception as error:
        outcome = _Broke(where(error))
    answer.send(outcome)
