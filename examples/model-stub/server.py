"""Stands in for a language model, so the stack runs without one: OpenAI's two routes, on the standard library alone.

It reads no meaning, it compares the words of titles. ``POST /v1/embeddings``: a vector of the first line's words.
``POST /v1/chat/completions``: where a report goes (``PlaceAnswer``): the same story when its title and a candidate
lead's share nearly all their words, a new story that follows it when they share about half, otherwise a new story
(what happened: the title); and as the headline the first title. A word with a slash (``owner/name``) weighs most, so
two repositories with one description stay apart. Good enough to see the parts work together, and for nothing else:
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


def first_title(report: dict[str, Any]) -> str:
    titles = report.get("titles") or [""]
    return str(titles[0])


def place(data: dict[str, Any]) -> dict[str, Any]:
    title = first_title(data["report"])
    likeness = {story["id"]: shared(title, first_title(story["lead"])) for story in data["candidates"]}
    likest = max(likeness, key=lambda story: likeness[story], default=None)
    if likest is not None and likeness[likest] >= SAME:
        return {"answer": {"verdict": "same", "story_id": likest, "subjects": []}}
    follows = likest if likest is not None and likeness[likest] >= DEVELOPMENT else None
    new = {"verdict": "new", "subjects": [], "happening": title, "occurrence": None, "happened_at": None}
    return {"answer": new | {"follows": follows}}


def headline(data: dict[str, Any]) -> dict[str, Any]:
    start = " ".join(data.get("text", "").split()[:18])
    return {"headline": data.get("title_1", ""), "summary": [start] if start else []}


ANSWERS = {"PlaceAnswer": place, "HeadlineAnswer": headline}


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
