"""Async tests run on asyncio, the loop the services run on; and the readings every test builds the same way."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import pytest

from checked_line.untrusted import UntrustedText
from contracts.ids import StoryId
from sameness.readings import Grade, GradedPair, PairId, ReportReading, StoryReading

SEEN = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass(frozen=True, slots=True)
class Readings:
    """Builds readings from plain words."""

    def report(self, title: str, text: str | None = None, *, readable: bool = True) -> ReportReading:
        return ReportReading(
            titles=(UntrustedText(title),),
            text=None if text is None else UntrustedText(text),
            readable=readable,
            seen=SEEN,
        )

    def story(self, number: int, title: str, *, happening: str | None = None) -> StoryReading:
        return StoryReading(
            story_id=StoryId(UUID(int=number)),
            subjects=(UntrustedText("Quillmark"),),
            happening=UntrustedText(happening or title),
            lead=self.report(title),
        )

    def pair(self, pair_id: str, a: str, b: str, grade: Grade = "same-news") -> GradedPair:
        return GradedPair(
            pair_id=PairId(pair_id),
            a=self.story(1, a),
            b=self.report(b),
            grade=grade,
            graded_by="a grader",
            graded_at=SEEN,
        )


@pytest.fixture
def readings() -> Readings:
    return Readings()
