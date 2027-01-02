"""The outside world, recorded, and an app that answers as told. Runs in the app image, on the standard library alone.

https://github.com and https://news.example.com (port 443, one answer for both): ``/trending`` the recorded page;
``/trending?rows=3&of=x`` its first three rows with every owner renamed ``x-<owner>``, so each test reads repositories
of its own; ``/feed`` a recorded feed, its news made today's and its links this host's; the articles it links to, each
a page with its entry's title, the one about aquariums as a page with nothing to read; ``/worst/<kind>`` five megabytes
that cost much memory; ``/<owner>/<name>`` a repository page. A list page or a feed answers 503 until the test that
reads it opens it, because the clock reads every new source once by itself.
http port 8000, the tests' own: ``GET /requests`` every page asked for; ``POST /open`` ``{"path"}`` opens a list;
``POST /fail`` ``{"path", "times"}`` answers 500 for a page that often; ``POST /v1/events`` answers each event from the
list of answers in its own body, the last one again and again, after the ``seconds`` the body names; ``GET /calls`` each
event's calls, with when each ``began`` and ``ended``."""

import json
import re
import ssl
import threading
import time
from collections import Counter
from email.utils import formatdate
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PAGES = Path("/web/pages")
TRENDING = (PAGES / "github_trending.html").read_text(encoding="utf-8")
REPOSITORY = (PAGES / "github_readme.html").read_text(encoding="utf-8")
FEED = (
    (PAGES / "feed_techcrunch.xml")
    .read_text(encoding="utf-8")
    .replace("https://techcrunch.com", "https://news.example.com")
)
ARTICLE = (PAGES / "article.html").read_text(encoding="utf-8")
ARTICLE_TITLE = "Opalridge closes its last quarry"
TITLES = {
    urlsplit(link).path: title
    for title, link in re.findall(r"<item>\s*<title>([^<]*)</title>\s*<link>([^<]*)</link>", FEED)
}
"""Each article's path, and its entry's title in the feed."""
WALLED = (PAGES / "article_walled.html").read_text(encoding="utf-8")

PAGE_BYTES = 5 * 1024 * 1024
"""The Fetcher's own limit."""
WORST = {
    "article": ("<html><body><article>", "<p>a b<b>c</b></p>", ""),
    "links": ("<html><body><article>", f"<p>{'lorem ipsum dolor ' * 8}<a href='/a'>x</a></p>", ""),
    "feed": (
        "<rss version='2.0'><channel>",
        "<item><title>a b</title><link>https://example.com/a</link></item>",
        "</channel></rss>",
    ),
    "answer": (  # what is read of it is nearly as large, and goes through the app
        "<rss version='2.0'><channel>",
        f"<item><title>{'a b ' * 50}</title><link>https://example.com/a</link><!-- {'.' * 130} --></item>",
        "</channel></rss>",
    ),
}

lock = threading.Lock()
requests: list[str] = []
failures: Counter[str] = Counter()
opened: set[str] = set()
calls: dict[str, list[dict[str, str]]] = {}


def first_rows(rows: int, prefix: str) -> str:
    kept = re.findall(r'<article class="Box-row">.*?</article>', TRENDING, re.DOTALL)[:rows]
    return "".join(re.sub(r'href="/(?=[\w-]+/[\w.-]+")', f'href="/{prefix}-', row) for row in kept)


class Answering(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, status: int, body: str, content_type: str = "application/json") -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        """Quiet: ``/requests`` and ``/calls`` say more."""


class GitHub(Answering):
    def do_GET(self) -> None:
        address = urlsplit(self.path)
        with lock:
            requests.append(self.path)
            failing = failures[address.path] > 0
            failures[address.path] -= failing
            closed = address.path in {"/trending", "/feed"} and self.path not in opened
        if closed:
            return self.answer(HTTPStatus.SERVICE_UNAVAILABLE, "", "text/html")
        if failing:
            return self.answer(HTTPStatus.INTERNAL_SERVER_ERROR, "", "text/html")
        if address.path == "/trending":
            query = parse_qs(address.query)
            page = first_rows(int(query["rows"][0]), query["of"][0]) if query else TRENDING
            return self.answer(HTTPStatus.OK, page, "text/html; charset=utf-8")
        if address.path == "/feed":
            today = re.sub(r"(?<=<pubDate>)[^<]+", formatdate(usegmt=True), FEED)
            return self.answer(HTTPStatus.OK, today, "application/rss+xml; charset=utf-8")
        if address.path.startswith("/worst/"):
            start, unit, end = WORST[address.path.removeprefix("/worst/")]
            page = start + unit * ((PAGE_BYTES - len(start + end)) // len(unit)) + end
            return self.answer(HTTPStatus.OK, page, "text/html; charset=utf-8")
        if address.path.count("/") > 3:  # /2026/01/01/<name>/
            article = ARTICLE.replace(ARTICLE_TITLE, TITLES.get(address.path, ARTICLE_TITLE))
            return self.answer(HTTPStatus.OK, WALLED if "aquariums" in address.path else article, "text/html")
        page = REPOSITORY.replace("sable-otter/otterlint", address.path.strip("/"))
        return self.answer(HTTPStatus.OK, page, "text/html; charset=utf-8")


class Control(Answering):
    def do_GET(self) -> None:
        with lock:
            self.answer(HTTPStatus.OK, json.dumps(requests if self.path == "/requests" else calls))

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path == "/open":
            with lock:
                opened.add(body["path"])
            return self.answer(HTTPStatus.OK, "{}")
        if self.path == "/fail":
            with lock:
                failures[body["path"]] = body["times"]
            return self.answer(HTTPStatus.OK, "{}")
        began = time.monotonic()
        time.sleep(body.get("seconds", 0))
        with lock:
            made = calls.setdefault(self.headers["ce_id"], [])
            status, reply = body["answers"][min(len(made), len(body["answers"]) - 1)]
            when = {"began": str(began), "ended": str(time.monotonic())}
            made.append({name.lower(): value for name, value in self.headers.items()} | when)
        return self.answer(status, json.dumps(reply))


if __name__ == "__main__":
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/web/tls/web.pem")
    github = ThreadingHTTPServer(("", 443), GitHub)
    github.socket = tls.wrap_socket(github.socket, server_side=True)
    threading.Thread(target=github.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("", 8000), Control).serve_forever()
