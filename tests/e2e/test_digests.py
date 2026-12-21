"""The Digest desk in the published stack: an article revision the Reader tells gets one digest, its facts naming
passages of that revision (RS7), from the model's stand-in, which states one fact per passage. Its source's name starts
``protocol-`` so that the tracer, which counts every other repository in the feed, leaves its story out."""

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tests.e2e.conftest import Stack

pytestmark = pytest.mark.timeout(400)


def test_an_article_revision_gets_one_digest_whose_facts_name_its_passages(stack: "Stack") -> None:
    stack.open_list("protocol-digest")
    _, read_id = stack.read("protocol-digest", "2026-01-01T00:00Z")
    item_id = stack.tap.until(1, "items", "news.item.seen.v1", readId=read_id)[0].data["itemId"]
    article = stack.tap.until(1, "articles", "news.article.rendered.v1", seconds=120, itemId=item_id)[0].data
    digest = stack.tap.until(
        1, "digests", "news.article.digest.v1", seconds=120, itemId=item_id, revision=article["revision"]
    )[0].data

    passages = {place for place, part in enumerate(article["body"]) if part["kind"] == "passage"}
    assert digest["madeBy"] == "digest=stub;verify=stub"
    if digest.get("withheld") is None and passages:
        assert digest["facts"]
    assert all(set(fact["passages"]) <= passages for fact in digest["facts"])
    assert len({fact["id"] for fact in digest["facts"]}) == len(digest["facts"])
