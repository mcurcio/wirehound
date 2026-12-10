from pydantic import TypeAdapter

from checked_line.untrusted import UntrustedText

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
