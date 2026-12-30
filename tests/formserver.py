"""The loopback form server of the browser tests: it serves `pages/` and records every request,
WebSocket handshakes included."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

PAGES = Path(__file__).parent / "pages"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".png": "image/png"}


@dataclass
class Request:
    method: str
    path: str
    query: str
    headers: dict = field(default_factory=dict)
    body: bytes = b""


class FormServer:
    """`pages` adds texts to serve by path, `redirects` paths that answer 302."""

    def __init__(self, address: str = "127.0.0.1") -> None:
        self.requests: list[Request] = []
        self.pages: dict[str, str] = {}
        self.redirects: dict[str, str] = {}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args) -> None:
                pass

            def _record(self) -> Request:
                parts = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                found = Request(self.command, parts.path, parts.query, dict(self.headers), body)
                owner.requests.append(found)
                return found

            def _send(self, status: int, body: bytes, kind: str, **headers) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_GET(self) -> None:
                path = self._record().path
                if path in owner.redirects:
                    return self._send(302, b"", "text/plain", Location=owner.redirects[path])
                name = path.removeprefix("/desks/7/") or "office.html"
                text = owner.pages.get(name)
                file = PAGES / name
                if text is None and "/" not in name and file.is_file():
                    text = file.read_text(encoding="utf-8")
                if text is None:
                    return self._send(404, b"no such page", "text/plain")
                kind = TYPES.get(Path(name).suffix, TYPES[".html"])
                return self._send(200, text.encode(), kind)

            do_HEAD = do_GET

            def do_POST(self) -> None:
                self._record()
                self._send(200, b"<!doctype html><title>Thank you</title>", TYPES[".html"])

            do_PUT = do_PATCH = do_DELETE = do_POST

        self.server = ThreadingHTTPServer((address, 0), Handler)
        self.server.daemon_threads = True
        self.host = f"{address}:{self.server.server_address[1]}"
        self.url = f"http://{self.host}/desks/7/"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def site(self) -> dict:
        """The `sites.office` entry for this server."""
        return {
            "hosts": [self.host],
            "submit_selectors": ["#send"],
            "submit_paths": [r"^/desks/\d+/send$"],
            "allow_post": [r"^/desks/\d+/file$"],
            "query": ["lang"],
        }

    def beyond(self, *expected: str) -> list[tuple[str, str]]:
        """Requests other than plain GETs of the expected paths (and the icon)."""
        fine = {"/desks/7/", "/favicon.ico", *expected}
        return [
            (r.method, r.path + ("?" + r.query if r.query else ""))
            for r in self.requests
            if not (r.method == "GET" and r.path in fine and not r.query)
        ]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(5)
