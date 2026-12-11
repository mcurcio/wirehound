import xml.etree.ElementTree as ET

from hypothesis import given
from hypothesis import strategies as st
from pydantic import TypeAdapter

from checked_line.untrusted import UntrustedText, storable

TEXT = TypeAdapter(UntrustedText)


def test_repr_never_shows_the_text() -> None:
    text = UntrustedText("a secret")
    assert repr(text) == str(text) == f"{text}" == "UntrustedText(8 chars)"
    assert text.untrusted_str() == "a secret"


def test_the_wire_form_is_the_plain_string() -> None:
    text = UntrustedText("<b>")
    assert TEXT.dump_json(text) == b'"<b>"'
    assert TEXT.validate_json(TEXT.dump_json(text)) == text
    assert TEXT.validate_python(text) is text
    assert TEXT.json_schema(mode="serialization") == TEXT.json_schema() == {"type": "string"}


@given(st.text(st.characters(exclude_characters="\r")))
def test_storable_text_fits_every_place_it_is_written_to(text: str) -> None:
    kept = storable(text)
    assert "\x00" not in kept
    assert kept.encode().decode() == kept
    element = ET.Element("title")
    element.text = kept
    assert (ET.fromstring(ET.tostring(element)).text or "") == kept  # noqa: S314 - our own document


def test_storable_text_loses_nothing_else() -> None:
    assert storable("a\tb\r\n \u200d \x85 \U0001f468") == "a\tb\r\n \u200d \x85 \U0001f468"
    assert storable("a\x00b\x1bc\ud800d\ufffee\uffff") == "abcde"
