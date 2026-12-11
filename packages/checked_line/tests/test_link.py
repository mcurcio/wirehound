from urllib.parse import urlsplit

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import TypeAdapter, ValidationError

from checked_line.link import MAX_LINK_LENGTH, CheckedLink, LinkRefusal, check_link
from primitives.result import Err, Ok

LINK = TypeAdapter(CheckedLink)

PIECES = [
    *("a", "b", "A", "com", "example", "xn--", "utm_source=x", "ref=1", "ref", "fbclid", "%75tm_a", "q=1"),
    *("%", "%2", "%2e", "%41", "%0a", "%25", "41", ".", "..", "/", "//", "/../", "/./", "?", "&", "&&", "=", "#"),
    *("<b>", '"', "`", "\\", "@", ":", "[", "]", "|", "\u00e9", "\u00df", "\u3002", "\uff0f", "\u200d", " ", "\n"),
]
tails = st.one_of(st.text(), st.lists(st.sampled_from(PIECES), max_size=14).map("".join))
raw_links = st.one_of(
    st.text(),
    tails.map(lambda tail: f"https://{tail}"),
    tails.map(lambda tail: f"https://example.com/{tail}"),
    tails.map(lambda tail: f"https://example.com?{tail}"),
)


def refusal(raw: str) -> LinkRefusal | None:
    match check_link(raw):
        case Ok():
            return None
        case Err(error=error):
            return error


@given(raw_links)
def test_an_accepted_link_is_a_fixed_point(raw: str) -> None:
    match check_link(raw):
        case Ok(value=link):
            assert check_link(link) == Ok(link)
            assert LINK.validate_json(LINK.dump_json(link)) == link
        case Err():
            pass


@given(raw_links)
def test_an_accepted_link_is_inert_https_to_a_named_host(raw: str) -> None:
    match check_link(raw):
        case Ok(value=link):
            assert link.isascii()
            assert link.isprintable()
            assert not set(link) & set(' <>"`\\{}|^[]')
            assert len(link) <= MAX_LINK_LENGTH
            parts = urlsplit(link)
            assert parts.scheme == "https"
            assert parts.netloc == parts.hostname
            assert "." in parts.netloc
            assert not {".", ".."} & set(parts.path.split("/"))
        case Err():
            pass


@given(st.text(max_size=5), st.characters(categories=["Cc", "Cs", "Zs", "Zl", "Zp"]), st.text(max_size=5))
def test_whitespace_and_controls_are_refused(before: str, char: str, after: str) -> None:
    assert refusal(f"https://example.com/{before}{char}{after}") == "bad-characters"
    assert refusal(f"https://example.com/{char}") == "bad-characters"


@given(st.ip_addresses())
def test_ip_literals_are_refused(address: object) -> None:
    host = f"[{address}]" if ":" in str(address) else str(address)
    assert refusal(f"https://{host}/") == "not-public-host"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", "not-https"),
        ("http://example.com/", "not-https"),
        ("//example.com/", "not-https"),
        ("javascript:alert(1)", "not-https"),
        ("https://user@example.com/", "credentials-or-port"),
        ("https://user:pass@example.com/", "credentials-or-port"),
        ("https://example.com:443/", "credentials-or-port"),
        ("https://example.com:/", "credentials-or-port"),
        ("https://example.com\\@example.org/", "credentials-or-port"),
        ("https:", "not-public-host"),
        ("https:///path", "not-public-host"),
        ("https://localhost/", "not-public-host"),
        ("https://server/", "not-public-host"),
        ("https://app.localhost/", "not-public-host"),
        ("https://printer.local/", "not-public-host"),
        ("https://db.prod.internal./", "not-public-host"),
        ("https://router.home.arpa/", "not-public-host"),
        ("https://nas.lan/", "not-public-host"),
        ("https://2130706433/", "not-public-host"),
        ("https://0x7f.1/", "not-public-host"),
        ("https://127.0.0.0x1/", "not-public-host"),
        ("https://\uff11\uff12\uff17.0.0.1/", "not-public-host"),
        ("https://[::1/", "not-public-host"),
        ("https://a..example.com/", "not-public-host"),
        ("https://-a.example.com/", "not-public-host"),
        ("https://%65xample.com/", "not-public-host"),
        ("https://example.com\\.example.org/", "not-public-host"),
        ("https://fa\u00df.example.com/", "not-public-host"),
        (f"https://{'a' * 64}.com/", "not-public-host"),
        (" https://example.com/", "bad-characters"),
        ("https://exam\tple.com/", "bad-characters"),
        ("https://example.com/" + "a" * MAX_LINK_LENGTH, "too-long"),
        # Short once normalised, and refused all the same: normalising costs time by the length given.
        ("https://example.com/?ref=" + "%41" * MAX_LINK_LENGTH, "too-long"),
        ("\t" * 3 * MAX_LINK_LENGTH, "too-long"),
    ],
)
def test_refusals(raw: str, expected: LinkRefusal) -> None:
    assert refusal(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("HTTPS://WWW.Example.COM", "https://www.example.com/"),
        ("https://example.com./a", "https://example.com/a"),
        ("https://b\u00fccher.example.com/", "https://xn--bcher-kva.example.com/"),
        ("https://example.com/a/./b/../c", "https://example.com/a/c"),
        ("https://example.com/%7euser/%c3%a9/\u00e9", "https://example.com/~user/%C3%A9/%C3%A9"),
        ('https://example.com/"<b>"', "https://example.com/%22%3Cb%3E%22"),
        ("https://example.com/a/%2E%2e/b", "https://example.com/b"),
        ("https://example.com/%2541%zz", "https://example.com/%2541%25zz"),
        ("https://example.com/a//b/", "https://example.com/a//b/"),
        ("https://example.com/?utm_source=x&b=2&fbclid=1&a=1&gclid=2&ref=z", "https://example.com/?b=2&a=1"),
        ("https://example.com/?%75tm_source=x", "https://example.com/"),
        ("https://example.com/?reference=1&preref=2", "https://example.com/?reference=1&preref=2"),
        ("https://example.com/log?#v1.2", "https://example.com/log#v1.2"),
    ],
)
def test_normal_form(raw: str, expected: str) -> None:
    assert check_link(raw) == Ok(expected)


def test_length_is_judged_after_tracking_parameters_go() -> None:
    assert check_link("https://example.com/?utm_content=" + "a" * MAX_LINK_LENGTH) == Ok("https://example.com/")


def test_the_wire_form_is_checked_again_on_every_read() -> None:
    assert type(LINK.validate_json('"https://example.com/a"')) is CheckedLink
    with pytest.raises(ValidationError, match="not-https"):
        LINK.validate_json('"http://example.com/a"')
