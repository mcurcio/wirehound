"""Hard rules proved by the type checker. Never executed: mypy checks this file on every run.

Each violation below is written out and marked ``# type: ignore[<code>]``. mypy runs with ``warn_unused_ignores``
(part of ``strict``), so if a change ever makes a violation type-check (a public constructor, a ``tools``
parameter, ids that take ``object``), its ignore becomes unused and mypy fails. Prior art: typeshed's
``test_cases``. Each ``ok_*`` line shows the permitted form still type-checks.
"""

from checked_line.line import CheckedLine, check_line
from checked_line.link import CheckedLink, check_link
from checked_line.untrusted import UntrustedText
from contracts.ids import Host, ItemId, SourceId
from contracts.internal.events import Member
from contracts.published import KeyPoint, Lead, Summary
from models.port import JudgeTask, ModelPort, PromptRef
from primitives.result import Err, Ok
from story_desk.domain.headline import HeadlineAnswer, StoryWords


def rule_checked_line_only_from_check_line(raw: UntrustedText) -> None:
    """A CheckedLine (or CheckedLink) cannot be built without the witness only check_line (check_link) holds."""
    CheckedLine("A headline")  # type: ignore[call-arg]
    CheckedLink("https://example.com/a")  # type: ignore[call-arg]
    line: CheckedLine = "A headline"  # type: ignore[assignment]
    link: CheckedLink = "https://example.com/a"  # type: ignore[assignment]
    match check_line(raw):
        case Ok(value=ok_line):
            ok_headline: CheckedLine = ok_line
        case Err(error=refusal):
            _ = refusal
    match check_link("https://example.com/a"):
        case Ok(value=ok_link):
            ok_lead: CheckedLink = ok_link
        case Err():
            pass
    _ = (line, link, ok_headline, ok_lead)


def rule_untrusted_text_is_not_a_string(raw: UntrustedText) -> None:
    """Outside text never flows into a str-typed place without an explicit, greppable unwrap."""
    as_str: str = raw  # type: ignore[assignment]
    headline: CheckedLine = raw  # type: ignore[assignment]
    check_link(raw)  # type: ignore[arg-type]
    _ = as_str, headline


def rule_unchecked_text_never_reaches_a_published_field(
    raw: UntrustedText, text: str, link: CheckedLink, line: CheckedLine
) -> None:
    """Contract fields typed CheckedLine/CheckedLink refuse plain and untrusted strings at construction."""
    Lead(url=text, publisher=Host("example.com"), readable=True)  # type: ignore[arg-type]
    Lead(url=raw, publisher=Host("example.com"), readable=True)  # type: ignore[arg-type]
    Lead(url=link, publisher=Host("example.com"), readable=True, image=text)  # type: ignore[arg-type]
    Lead(url=link, publisher=Host("example.com"), readable=True, image=link)
    Summary(opening=(raw,))  # type: ignore[arg-type]
    Summary(opening=(line,), key_points=(text,))  # type: ignore[arg-type]
    Summary(opening=(line,), key_points=(line,))  # type: ignore[arg-type]
    Summary(opening=(line,), key_points=(KeyPoint(line=line),))
    HeadlineAnswer(headline=text, opening=(), key_points=())  # type: ignore[arg-type]
    HeadlineAnswer(headline=raw, opening=(raw,), key_points=(raw,))
    StoryWords(headline=raw, summary=None)  # type: ignore[arg-type]
    StoryWords(headline=line, summary=Summary(opening=(line,)))


async def rule_judge_has_no_tools(port: ModelPort, data: UntrustedText) -> None:
    """The dual-LLM rule: neither the judge call nor its task can carry tools."""
    prompt = PromptRef(name="headline", version="1", text="")
    task = JudgeTask(prompt=prompt, data={"title": data}, answer=HeadlineAnswer, about={})
    await port.judge(task, tools=[{"type": "function"}])  # type: ignore[call-arg]
    JudgeTask(prompt=prompt, data={"title": data}, answer=HeadlineAnswer, about={}, tools=[])  # type: ignore[call-arg]
    JudgeTask(prompt=prompt, data={"title": "raw"}, answer=HeadlineAnswer, about={})  # type: ignore[dict-item]
    await port.judge(task)


def rule_outside_text_is_never_an_instruction_or_an_id(raw: UntrustedText, item: ItemId) -> None:
    """The prompt's own words and a trace's ids are ours; outside text is in a task's data and nowhere else."""
    prompt = PromptRef(name="headline", version="1", text=raw)  # type: ignore[arg-type]
    JudgeTask(prompt=prompt, data={"title": raw}, answer=HeadlineAnswer, about={"item": raw})  # type: ignore[dict-item]
    JudgeTask(prompt=prompt, data={"title": raw}, answer=HeadlineAnswer, about={"item": item})


def rule_ids_do_not_mix(source: SourceId, item: ItemId, link: CheckedLink) -> None:
    """One string-backed id is never accepted where another is expected."""
    publisher = Host("example.com")
    Member(item_id=source, revision=1, readable=True, source_id=source, publisher=publisher, link=link)  # type: ignore[arg-type]
    Member(item_id=item, revision=1, readable=True, source_id=source, publisher=publisher, link=link)
