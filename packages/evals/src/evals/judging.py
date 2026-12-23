"""The rubric's judges, called directly: by an eval set's run, which grades each candidate's answer with the same
judges, prompts and variables as the live rules (``rubric.RULES``), on its own key.

Langfuse puts each variable's value into the judge prompt in place of its ``{{variable}}`` and asks for the score as
its output definition says; :func:`judge_call` does the same, so a judge grades a candidate as it grades a live call."""

import re
from collections.abc import Mapping
from typing import Final, final

from pydantic import BaseModel, ConfigDict

from checked_line.untrusted import UntrustedText
from evals.rubric import JUDGES, RULES, SCORE_CONFIGS, RuleSpec, judge_variables
from models.port import ReplayPort, SentCall
from models.wire import sent
from primitives.result import Err, Ok

_JUDGE: Final = {judge.name: judge for judge in JUDGES}
_TYPE: Final = {config.name: config.data_type for config in SCORE_CONFIGS}
_VARIABLE: Final = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")
"""As Langfuse reads a judge prompt's variables (``rubric.judge_variables``)."""


class BooleanVerdict(BaseModel):
    """A ``BOOLEAN`` judge's answer: its reasoning, then the value."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    reasoning: UntrustedText
    value: bool


@final
class UnknownJudgeError(LookupError):
    """A judge or a rule the rubric does not hold, or a judge whose score is not ``BOOLEAN``."""


def rule_of(observation: str) -> RuleSpec:
    """The live rule that grades the calls named ``observation``. Raises :class:`UnknownJudgeError`."""
    for rule in RULES:
        if rule.observation == observation:
            return rule
    raise UnknownJudgeError(f"no rule grades {observation!r}")


def judge_call(judge: str, variables: Mapping[str, str]) -> SentCall:
    """The judge ``judge``'s call: its score's instructions and answer schema as the instructions, and its prompt
    with each ``{{variable}}`` replaced by its value as the data. Raises :class:`UnknownJudgeError` for a judge the
    rubric does not hold or that writes no ``BOOLEAN`` score, and ``KeyError`` for a variable its prompt uses and
    ``variables`` lacks."""
    spec = _JUDGE.get(judge)
    if spec is None or _TYPE[judge] != "BOOLEAN":
        raise UnknownJudgeError(f"{judge!r} is not a boolean judge of the rubric")
    template = spec.prompt_text()
    missing = judge_variables(template) - variables.keys()
    if missing:
        raise KeyError(", ".join(sorted(missing)))
    # One pass: a value that holds a ``{{variable}}`` of its own (a source's text can) is never filled in.
    text = _VARIABLE.sub(lambda found: variables[found.group(1)], template)
    instructions = f"Reasoning: {spec.reasoning_instructions}\nValue: {spec.value_instructions}"
    return SentCall(instructions=sent(instructions, {}, BooleanVerdict).instructions, data=text)


async def judged(judges: ReplayPort, judge: str, variables: Mapping[str, str]) -> tuple[bool | None, str]:
    """``judge``'s value and reasoning on ``variables``; ``None`` and why, when its call failed."""
    match await judges.replay(judge_call(judge, variables), BooleanVerdict, name=judge):
        case Ok(value=verdict):
            return verdict.value, verdict.reasoning.untrusted_str()
        case Err(error=error):
            return None, f"the judge's call failed: {error}"
