"""What the judge reads: built the same way wherever it is built, so one text is one case everywhere."""

from typing import TYPE_CHECKING
from uuid import UUID

from checked_line.untrusted import UntrustedText
from primitives.fingerprint import fingerprint_of, fingerprint_of_parts
from sameness.readings import (
    EMBEDDED_CHARACTERS,
    JUDGED_CHARACTERS,
    KnownSubject,
    NewSubject,
    ReportReading,
    StoryDescription,
    SubjectId,
    meaning_text,
    reading_fingerprint,
)

if TYPE_CHECKING:
    from packages.sameness.tests.conftest import Readings

HIDDEN = "​⁦"


def test_titles_are_pruned_each_once_and_none_that_says_nothing(readings: "Readings") -> None:
    titles = (f"New {HIDDEN}release", " ", "New release", "Older title", HIDDEN, "x" * (JUDGED_CHARACTERS + 5))
    reading = ReportReading(
        titles=tuple(UntrustedText(title) for title in titles),
        text=None,
        readable=False,
        seen=readings.report("a").seen,
    )
    assert [title.untrusted_str() for title in reading.titles] == [
        "New release",
        "Older title",
        "x" * JUDGED_CHARACTERS,
    ]


def test_text_is_cut_and_none_when_it_says_nothing(readings: "Readings") -> None:
    assert readings.report("a", f" {HIDDEN} ").text is None
    long = readings.report("a", "y" * (JUDGED_CHARACTERS + 1)).text
    assert long is not None
    assert long.untrusted_str() == "y" * JUDGED_CHARACTERS


def test_meaning_text_is_the_titles_then_the_text_and_a_story_is_its_lead(readings: "Readings") -> None:
    report = readings.report("A title", "The text.")
    assert meaning_text(report).untrusted_str() == "A title\nThe text."
    story = readings.story(1, "A title", happening="Something else entirely")
    assert meaning_text(story).untrusted_str() == "A title"
    assert len(meaning_text(readings.report("t", "z" * 9_000)).untrusted_str()) == EMBEDDED_CHARACTERS
    assert meaning_text(readings.report(HIDDEN)).untrusted_str() == ""


def test_readings_that_embed_alike_are_one_case(readings: "Readings") -> None:
    report = readings.report("A title", "The text.")
    assert reading_fingerprint(report) == fingerprint_of(b"A title\nThe text.")
    assert reading_fingerprint(report) == reading_fingerprint(readings.report(f"A {HIDDEN}title", "The text. "))
    assert reading_fingerprint(report) != reading_fingerprint(readings.report("A title", "Another text."))


def test_a_description_is_named_by_its_content() -> None:
    guide = fingerprint_of_parts("a guide")
    known = KnownSubject(subject_id=SubjectId(UUID(int=7)), alias=UntrustedText("QM"))
    one = StoryDescription(subjects=(known,), happening=UntrustedText("Quillmark 4.2 is out"), written_under=guide)
    same = StoryDescription.model_validate_json(one.model_dump_json())
    other = one.model_copy(update={"subjects": (NewSubject(name=UntrustedText("Quillmark")),)})
    assert one.fingerprint == same.fingerprint
    assert one.fingerprint != other.fingerprint
