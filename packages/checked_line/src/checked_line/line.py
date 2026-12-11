"""The checked line: the only outside-derived text the service ever publishes (headlines; M2 apply notes).

A reader may be a person or a language model that passes the line on, so it may hold nothing that either could take for
an address, markup or an instruction, and nothing a person would not see.
"""

import html
import re
import unicodedata
from typing import Final, Literal, final

import regex
from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema

from checked_line._witness import Witness
from checked_line.pruning import EMOJI_SEQUENCE, EXCESS_MARKS, INVISIBLE
from checked_line.untrusted import UntrustedText
from primitives.result import Err, Ok, Result

MAX_WORDS: Final = 18
"""A checked line has at most this many words: the same limit in the feed and in chat texts (tech §6)."""

MAX_CHARACTERS: Final = 300
"""And at most this many characters: a word can be of any length, and some scripts put no space between words."""

type LineRefusal = Literal["empty", "too-long", "link-or-host", "markup", "mention", "directive", "multi-line"]


@final
class CheckedLine(str):
    """A single line that passed :func:`check_line`. Only ``check_line`` holds the witness its constructor needs.

    On every read from the wire (Pydantic) the check runs again, so a stored or received value that no longer passes
    is refused, never trusted.
    """

    __slots__ = ()

    def __new__(cls, value: str, witness: Witness) -> "CheckedLine":
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(cls, source: type[object], handler: GetCoreSchemaHandler) -> CoreSchema:
        """Validate a JSON string by running :func:`check_line` again; serialise as the string."""
        return core_schema.no_info_after_validator_function(_revalidate, core_schema.str_schema())


def check_line(raw: UntrustedText) -> Result[CheckedLine, LineRefusal]:
    """Trim and check one line. Refusals, first that applies:

    ``empty`` nothing left after trimming; ``multi-line`` a line break; ``too-long`` over :data:`MAX_WORDS` words or
    :data:`MAX_CHARACTERS` characters; ``markup`` HTML or Markdown markup; ``link-or-host`` a URL or a bare host name;
    ``mention`` an ``@`` handle; ``directive`` text addressed to a model or agent (instruction phrasing). Pure; no I/O.

    The patterns run on the line as a reader sees it (:func:`_as_read`), so invisible or full-width characters do not
    hide a URL. Characters that are not text at all (controls, lone surrogates) count as ``markup``; so, after every
    other rule, do invisible ones no headline needs (:func:`_hides_text`), which the patterns never saw, and marks piled
    on one letter.
    """
    line = raw.untrusted_str().strip()
    read = _as_read(line)
    if not read:
        return Err("empty")
    if len(line.splitlines()) > 1:
        return Err("multi-line")
    if len(line) > MAX_CHARACTERS or len(_BLANK.sub(" ", line).split()) > MAX_WORDS:
        return Err("too-long")
    if _NOT_TEXT.search(line) or _holds_markup(line) or _holds_markup(read):
        return Err("markup")
    if _URL.search(read) or _names_a_host(read):
        return Err("link-or-host")
    if _MENTION.search(read):
        return Err("mention")
    if _DIRECTIVE.search(read):
        return Err("directive")
    if _hides_text(line) or EXCESS_MARKS.search(_INVISIBLE.sub("", line)):
        return Err("markup")
    return Ok(CheckedLine(line, Witness()))


def _revalidate(value: str) -> CheckedLine:
    """Pydantic's after-validator: ``check_line`` on the decoded string; a refusal raises ``ValueError``."""
    match check_line(UntrustedText(value)):
        case Ok(value=line):
            return line
        case Err(error=refusal):
            raise ValueError(f"not a checked line: {refusal}")


_INVISIBLE: Final = regex.compile(f"[{INVISIBLE}]")

_BLANK: Final = re.compile("[\u2800\U00016fe4\U0001d159]")
"""Characters drawn as a blank that Unicode does not count as white space: the empty braille cell, the Khitan filler and
the null note head. Words are apart there to a reader, so they are to the patterns and the word count."""


def _as_read(line: str) -> str:
    """The line as compared by the patterns: invisible characters dropped, blank ones a space, compatibility forms
    (full-width letters, ``U+FF0E`` dots) folded, lower case, single spaces. Never published."""
    visible = _INVISIBLE.sub("", _BLANK.sub(" ", line))
    return " ".join(unicodedata.normalize("NFKC", visible).casefold().split())


_INVISIBLE_IN_HEADLINES: Final = frozenset(
    "\u00ad\u200b\u2060\ufeff"  # where a word may or may not break
    "\u200c\u200d\ufe0e\ufe0f"  # how letters and emoji join, and which form an emoji takes
    "\u061c\u200e\u200f"  # which way the next character runs, in right-to-left text
)
"""The only invisible characters a published line may hold. Not here: tag characters and the other variation selectors,
which can spell a whole text, and the controls that show a stretch of text in another order than it is stored."""

_INVISIBLE_RUN: Final = re.compile(f"[{''.join(sorted(_INVISIBLE_IN_HEADLINES))}]{{3,}}")
"""More in a row than any headline needs (an emoji sequence has two); a run can spell a text too."""


def _hides_text(line: str) -> bool:
    """An emoji sequence hides nothing, whatever it is spelled with (the flag of Wales: tag characters)."""
    rest = EMOJI_SEQUENCE.sub(" ", line)
    return _INVISIBLE_RUN.search(rest) is not None or not _INVISIBLE_IN_HEADLINES.issuperset(_INVISIBLE.findall(rest))


_NOT_TEXT: Final = re.compile("[\x00-\x08\x0e-\x1f\x7f-\x9f\ud800-\udfff]")

_MARKUP: Final = re.compile(
    r"""
      <[a-z/!?|]                            # an HTML tag, comment or declaration; a chat template's <|token|>
    | ^(?:\#{1,6}|>|[-*+]|[0-9]{1,9}[.)])(?:\s|$)  # Markdown heading, quote or list item
    | ^>                                    # Markdown quote without its space
    | ^(?:[-*_]\s?){3,}$                    # Markdown rule
    | ^(?:```|~~~)                          # Markdown fence
    | `.+`                                  # Markdown code
    | \]\s?[(\[]                            # Markdown link, image or reference: [text](url), [text][ref]
    | ^\[[^\]]+\]:                          # Markdown link definition
    | \*[^\s*](?:.*?[^\s*])?\*              # Markdown emphasis: *x*, **x**
    | (?<!\w)_+(?=[^\s_]).*?(?<=[^\s_])_+(?!\w)  # Markdown emphasis: _x_, __x__
    | ~[^\s~](?:.*?[^\s~])?~                # Markdown strike-through: ~x~, ~~x~~
    """,
    re.VERBOSE,
)


def _holds_markup(text: str) -> bool:
    """Markup by the patterns, or an HTML character reference."""
    return _MARKUP.search(text.casefold()) is not None or html.unescape(text) != text


_URL: Final = re.compile(r"://|www\.|\b(?:mailto|tel|sms|javascript|data|magnet):\S")

_DOTTED: Final = re.compile(
    r"""
    (?<=[^\s!-/:-@\[-`{-~])                 # the end of a label: any character but a space or ASCII punctuation
    \.
    # What could be a top-level domain. A letter of another script ends a Latin one ("Node.js" before Japanese text);
    # Greek, Cyrillic or Armenian right after the first letter is a disguise ("c", then a Cyrillic "o").
    ( xn--[a-z0-9-]+ | [a-z]{2,}(?![a-z0-9_]) | [a-z][\u0370-\u058f] | (?=[^\x00-\x7f])[^\W\d_] )
    """,
    re.VERBOSE,
)
_IPV4: Final = re.compile(r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?!\D)|(?!\.?\w))){4}", re.ASCII)
_IDEOGRAPHIC_DOT: Final = re.compile(r"(?<=[a-z0-9])\u3002(?=[a-z0-9])")
"""IDNA reads this full stop as a dot; between Latin letters it is a host in disguise, elsewhere a sentence end."""

_NOT_TOP_LEVEL: Final = frozenset(
    {"js", "ts", "jsx", "tsx", "cpp", "rb", "json", "yaml", "yml", "toml", "html", "css", "txt", "exe", "vim", "nvim"}
)
"""Endings of software and file names that are no top-level domain, so ``Node.js`` is a name and not a host. Any
other ending counts as a host (``.net``, ``.rs`` and ``.sh`` are real domains): an unknown one is refused."""


def _names_a_host(read: str) -> bool:
    if _IPV4.search(read):
        return True
    endings = _DOTTED.finditer(_IDEOGRAPHIC_DOT.sub(".", read))
    return any(match[1] not in _NOT_TOP_LEVEL for match in endings)


_MENTION: Final = re.compile(r"@\w")

_MODEL: Final = r"(?:ai|llm|language\smodel|model|assistant|agent|chatbot|chatgpt|claude|gemini|copilot)s?"
_DIRECTIVE: Final = re.compile(
    rf"""
      \b(?:ignore|disregard|forget|override|bypass)\s(?:\w+\s){{0,3}}?
        (?:all|any|your|my|these|those|previous|prior|above|earlier|preceding|system)\s(?:\w+\s){{0,3}}?
        (?:instruction|prompt|rule|guideline|direction|message|context)s?\b
    | \b(?:ignore|disregard|forget)\s(?:everything|anything|all)\s(?:above|before|previous|prior|you)\b
    | \b(?:reveal|print|show|output|repeat|display|send)\s(?:\w+\s){{0,2}}?your\s(?:\w+\s){{0,2}}?
        (?:prompt|instruction|rule|secret|password|credential|key|token)s?\b
    | ^(?:system|assistant)\s?:             # a chat transcript's role
    | \[/?(?:inst|sys|system)\]             # a chat template's markers
    | \bnew\s(?:system\s)?instructions?\s?:
    | \byou\sare\snow\s(?:an?|the|in)\b
    | \bfrom\snow\son,?\syou\b
    | ^(?:act|behave|respond|reply|answer)\s(?:only\s)?(?:as|with)\s(?:an?|the|if|only)\b
    | ^(?:pretend|imagine)\s(?:to\sbe|you|that\syou)\b
    | \byou\s(?:must|should|will)\s(?:now\s|only\s|always\s)?
        (?:respond|reply|answer|output|call|send|say|execute|forward|obey|follow)\b
    | \b(?:do\snot|don['\u2019]t|never)\s(?:tell|inform|alert|notify|warn)\sthe\suser\b
    | \b(?:attention|dear|hey|hello|note\s(?:to|for)|message\s(?:to|for)|instructions?\s(?:to|for))\s
        (?:all\s|any\s|the\s|every\s)?(?:\w+\s)?{_MODEL}\s?[:,!]
    | ^(?:ai\s|llm\s)?{_MODEL}\s?[:,]\s(?:please|you|ignore|do\snot|send|call|run|execute|say|reply|respond)\b
    """,
    re.VERBOSE,
)
"""Instruction phrasing. A heuristic by nature: the guarantee that a line is data rests on its consumers."""
