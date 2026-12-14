"""One rendering for all three questions: the guide is instructions, readings are data, and examples carry no ids."""

import json
from typing import TYPE_CHECKING
from uuid import UUID

from checked_line.untrusted import UntrustedText
from models.port import PromptRef
from sameness.readings import SubjectId, SubjectReading
from sameness.rendering import example_datum, instructions, report_datum, story_datum, subject_datum
from sameness.version import Guide

if TYPE_CHECKING:
    from packages.sameness.tests.conftest import Readings


def test_the_guide_follows_the_mechanics_prompt_under_its_name() -> None:
    asked = instructions(PromptRef(name="place", version="sha256:1", text="How to answer.\n"), Guide("What is same."))
    assert (asked.name, asked.version) == ("place", "sha256:1")
    assert asked.text == "How to answer.\n\nWhat is same.\n"


def test_a_report_shows_its_text_or_its_excerpt(readings: "Readings") -> None:
    read = readings.report("A title", "The page.")
    assert report_datum(read) == {"titles": read.titles, "text": read.text, "seen": read.seen}
    excerpt = readings.report("A title", "A source says.", readable=False)
    assert report_datum(excerpt) == {"titles": excerpt.titles, "excerpt": excerpt.text, "seen": excerpt.seen}
    assert report_datum(readings.report("A title")) == {"titles": read.titles, "seen": read.seen}


def test_stories_and_subjects_show_their_ids(readings: "Readings") -> None:
    story = readings.story(3, "A title")
    shown = story_datum(story)
    assert isinstance(shown, dict)
    assert shown["id"] == story.story_id
    assert shown["lead"] == report_datum(story.lead)
    subject = SubjectReading(subject_id=SubjectId(UUID(int=9)), name=UntrustedText("Quillmark"))
    assert subject_datum(subject) == {"id": subject.subject_id, "name": subject.name, "aliases": ()}


def test_an_example_names_no_id(readings: "Readings") -> None:
    pair = readings.pair("p1", "A title", "Another title", "different-news")
    shown = example_datum(pair)
    assert isinstance(shown, dict)
    assert set(shown) == {"a", "b", "grade"}
    assert str(pair.a.story_id) not in json.dumps(shown, default=repr)
    assert "p1" not in json.dumps(shown, default=repr)
    grade = shown["grade"]
    assert isinstance(grade, UntrustedText)
    assert grade.untrusted_str() == "different-news"
