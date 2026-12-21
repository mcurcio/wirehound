"""Stands in for a language model, so the stack runs without one: OpenAI's two routes, on the standard library alone.

It reads no meaning, it compares the words of titles. ``POST /v1/embeddings``: a vector of the first line's words.
``POST /v1/chat/completions``: where a report goes (``PlaceAnswer``): the same story when one of its titles and one of
a candidate lead's share nearly all their words, a new story that follows it when they share about half, otherwise a
new story (what happened: its first title); as the headline the first title, and as the summary's opening the text's
first 18 words; a borderline story (``BorderlineAnswer``) is kept for the interest that shares most words with its
headline; an article's chunk (``DigestAnswer``) states one fact per passage, its first words, and every one verifies
(``VerifyAnswer``). An empty title (the page of an
article that could not be read) says nothing and is left out. A word with a slash (``owner/name``) weighs most, so two
repositories with one description stay apart. Good enough to see the parts work together, and for nothing else:
point ``MODEL_BASE_URL`` at a real endpoint to have news judged."""

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from zlib import crc32

DIMENSIONS = 512
SAME, DEVELOPMENT = 0.8, 0.4
"""From which share of common words on."""


def words(line: str) -> dict[str, int]:
    """Each word and its weight."""
    bare = (word.strip(".,:;!?\"'()").lower() for word in line.split())
    return {word: 20 if "/" in word else 1 for word in bare if word}


def shared(one: str, other: str) -> float:
    ones, others = words(one), words(other)
    every = ones | others
    return sum(weight for word, weight in every.items() if word in ones and word in others) / (sum(every.values()) or 1)


def vector(text: str) -> list[float]:
    made = [0.0] * DIMENSIONS
    for word, weight in words(text.split("\n")[0]).items():
        made[crc32(word.encode()) % DIMENSIONS] += weight
    return made if any(made) else [1.0] * DIMENSIONS


def titles(report: dict[str, Any]) -> list[str]:
    """Each title that says something, in the order given."""
    return [str(title) for title in report.get("titles") or [] if str(title).strip()]


def likeness(report: list[str], lead: list[str]) -> float:
    """The most words any title of the one shares with any of the other's."""
    return max((shared(one, other) for one in report for other in lead), default=0.0)


def place(data: dict[str, Any]) -> dict[str, Any]:
    told = titles(data["report"])
    title = told[0] if told else ""
    alike = {story["id"]: likeness(told, titles(story["lead"])) for story in data["candidates"]}
    likest = max(alike, key=lambda story: alike[story], default=None)
    if likest is not None and alike[likest] >= SAME:
        return {"answer": {"verdict": "same", "story_id": likest, "subjects": []}}
    follows = likest if likest is not None and alike[likest] >= DEVELOPMENT else None
    new = {"verdict": "new", "subjects": [], "happening": title, "occurrence": None, "happened_at": None}
    return {"answer": new | {"follows": follows}}


def headline(data: dict[str, Any]) -> dict[str, Any]:
    start = " ".join(data.get("text", "").split()[:18])
    return {"headline": data.get("title_1", ""), "opening": [start] if start else [], "key_points": []}


def borderline(data: dict[str, Any]) -> dict[str, Any]:
    """Keep, for the interest that shares the most words with the headline."""
    head = str(data.get("story", {}).get("headline", ""))
    interests = data.get("interests") or []
    best = max(interests, key=lambda each: shared(head, f"{each['label']} {each['about']}"), default=None)
    return {"decision": "keep" if best else "drop", "interest": best["id"] if best else None}


def digest(data: dict[str, Any]) -> dict[str, Any]:
    """One fact per passage: its first twelve words, held in the article's own voice."""
    facts = []
    for number, passage in enumerate(data.get("passages") or [], start=1):
        said = " ".join(str(passage).split()[:12]).rstrip(".,:;!?")
        if said:
            fact = {"line": said, "kind": "statement", "stance": "asserted", "attributed_to": None, "as_of": None}
            facts.append(fact | {"figures": [], "passages": [number], "quote": None})
    return {"facts": facts}


def verify(data: dict[str, Any]) -> dict[str, Any]:
    """Every claim holds."""
    return {"verdicts": [{"claim": number, "holds": True} for number in range(1, len(data.get("claims") or []) + 1)]}


ANSWERS = {
    "PlaceAnswer": place,
    "HeadlineAnswer": headline,
    "BorderlineAnswer": borderline,
    "DigestAnswer": digest,
    "VerifyAnswer": verify,
}


class Model(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self.answer({"status": "ok"})

    def do_POST(self) -> None:
        asked = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path == "/v1/embeddings":
            found = [
                {"object": "embedding", "index": place, "embedding": vector(text)}
                for place, text in enumerate(asked["input"])
            ]
            usage = {"prompt_tokens": 0, "total_tokens": 0}
            return self.answer({"object": "list", "model": asked["model"], "data": found, "usage": usage})
        if self.path == "/v1/chat/completions":
            judge = ANSWERS[asked["response_format"]["json_schema"]["name"]]
            message = {"role": "assistant", "content": json.dumps(judge(json.loads(asked["messages"][-1]["content"])))}
            choice = {"index": 0, "message": message, "finish_reason": "stop"}
            made = {"id": "stub", "object": "chat.completion", "created": 0, "model": asked["model"]}
            return self.answer(made | {"choices": [choice]})
        return self.answer({"error": {"message": "no such route"}}, HTTPStatus.NOT_FOUND)

    def answer(self, body: object, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        """Quiet: it is asked its health every few seconds."""


if __name__ == "__main__":
    ThreadingHTTPServer(("", 8000), Model).serve_forever()
