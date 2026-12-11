"""The outside world, recorded, and an app that answers as told. Runs in the app image, on the standard library alone.

https://github.com and https://news.example.com (port 443, one answer for both): ``/trending`` the recorded page;
``/trending?rows=3&of=x`` its first three rows with every owner renamed ``x-<owner>``, so each test reads repositories
of its own; ``/<owner>/<name>`` a repository page.
http port 8000, the tests' own: ``GET /requests`` every page asked for; ``POST /fail`` ``{"path", "times"}`` answers
500 for a page that often; ``POST /v1/events`` answers each event from the list of answers in its own body, the last one
again and again; ``GET /calls`` each event's calls."""

import json
import re
import ssl
import threading
from collections import Counter
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PAGES = Path("/web/pages")
TRENDING = (PAGES / "github_trending.html").read_text(encoding="utf-8")
REPOSITORY = (PAGES / "github_readme.html").read_text(encoding="utf-8")

lock = threading.Lock()
requests: list[str] = []
failures: Counter[str] = Counter()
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
        if failing:
            return self.answer(HTTPStatus.INTERNAL_SERVER_ERROR, "", "text/html")
        if address.path == "/trending":
            query = parse_qs(address.query)
            page = first_rows(int(query["rows"][0]), query["of"][0]) if query else TRENDING
            return self.answer(HTTPStatus.OK, page, "text/html; charset=utf-8")
        page = REPOSITORY.replace("sable-otter/otterlint", address.path.strip("/"))
        return self.answer(HTTPStatus.OK, page, "text/html; charset=utf-8")


class Control(Answering):
    def do_GET(self) -> None:
        with lock:
            self.answer(HTTPStatus.OK, json.dumps(requests if self.path == "/requests" else calls))

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path == "/fail":
            with lock:
                failures[body["path"]] = body["times"]
            return self.answer(HTTPStatus.OK, "{}")
        with lock:
            made = calls.setdefault(self.headers["ce_id"], [])
            status, reply = body["answers"][min(len(made), len(body["answers"]) - 1)]
            made.append({name.lower(): value for name, value in self.headers.items()})
        return self.answer(status, json.dumps(reply))


if __name__ == "__main__":
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/web/tls/web.pem")
    github = ThreadingHTTPServer(("", 443), GitHub)
    github.socket = tls.wrap_socket(github.socket, server_side=True)
    threading.Thread(target=github.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("", 8000), Control).serve_forever()
