"""The Digest desk in the published stack: each article revision the Reader tells gets one digest, its facts naming
passages of that revision (RS7), from the model's stand-in, which states one fact per passage."""

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = pytest.mark.timeout(400)


def test_an_article_revision_gets_one_digest_whose_facts_name_its_passages(stack: "Stack") -> None:
    digest = stack.tap.until(1, "digests", "news.article.digest.v1", seconds=180)[0].data
    (article,) = stack.tap.on(
        "articles", "news.article.rendered.v1", itemId=digest["itemId"], revision=digest["revision"]
    )
    passages = [place for place, part in enumerate(article.data["body"]) if part["kind"] == "passage"]
    assert digest["madeBy"] == "digest=stub;verify=stub"
    if digest.get("withheld") is None and passages:
        assert digest["facts"]
        for fact in digest["facts"]:
            assert set(fact["passages"]) <= set(passages)
    assert len({fact["id"] for fact in digest["facts"]}) == len(digest["facts"])
