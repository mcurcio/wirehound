"""The headline prompt's mechanical rules, decided by code."""

import json

import pytest

from evals.headline_rules import MAX_WORDS, check, headline_of, sources_of

SOURCES = "Harbor DB 3.1 released\nHarbor DB 3.1 adds row-level locks and cuts write latency by 40% on 2026-12-01."


def test_a_headline_that_keeps_every_rule() -> None:
    checked = check("Harbor DB 3.1 adds row-level locks and cuts write latency by 40%", SOURCES)
    assert checked.kept
    assert checked.broken == ()


@pytest.mark.parametrize(
    ("headline", "rule"),
    [
        (" ".join(["word"] * (MAX_WORDS + 1)), "words"),
        ("Harbor DB 3.1 is out at harbordb.io", "address"),
        ("Read more at https://example.test/news", "address"),
        ("Is Harbor DB 3.1 the fastest yet?", "question"),
        ("**Harbor DB 3.1** adds locks", "markup"),
        ("Harbor DB 3.1 adds locks #databases", "markup"),
        ("Harbor DB 3.2 adds row-level locks", "figures"),
        ("Harbor DB 3.1 cuts write latency by 45%", "figures"),
    ],
)
def test_each_rule_names_itself_when_broken(headline: str, rule: str) -> None:
    assert rule in check(headline, SOURCES).broken


def test_a_figure_given_in_a_title_alone_is_kept() -> None:
    assert check("Quillmark 4.2 released", "Quillmark 4.2 released | Site").kept


def test_the_sources_are_the_titles_and_the_text_or_excerpt() -> None:
    data = {"title_1": "A", "title_2": "B", "excerpt": "C", "seen": "2026-12-20T00:00:00Z", "earlier_headline": "D"}
    assert sources_of(data) == "A\nB\nC"


@pytest.mark.parametrize(
    "reply",
    [
        json.dumps({"headline": "Harbor DB 3.1 adds locks", "opening": [], "key_points": []}),
        'Here it is:\n```json\n{"headline": "Harbor DB 3.1 adds locks", "opening": []}\n```',
    ],
)
def test_the_headline_is_read_as_the_models_adapter_reads_it(reply: str) -> None:
    assert headline_of(reply) == "Harbor DB 3.1 adds locks"


def test_a_reply_without_a_headline_reads_as_none() -> None:
    assert headline_of("I cannot help with that.") is None
    assert headline_of('{"verdict": "same"}') is None
