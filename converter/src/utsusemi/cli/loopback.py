# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The review pages' server (`frame-review`, `menu-review`, `picture-review`): the loopback interface only (there is no
host argument), no request log, nothing cached. A request is answered only when it names this server as its host and
comes from no other page (`ours`); a POST also needs the page's token, made when the server starts (`Page.token`), so
no other page open in the owner's browser can read the pictures or write his tables."""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .. import common
from ..common import JsonObject

HOST = "127.0.0.1"
PNG, HTML = "image/png", "text/html; charset=utf-8"


class Page(BaseHTTPRequestHandler):
    """A review page's requests: `get` and `post` answer those that are this server's (see the module text)."""

    token = ""

    def get(self) -> None:
        raise NotImplementedError

    def post(self) -> None:
        raise NotImplementedError

    def do_GET(self) -> None:
        if not self.ours():
            return self.send_json(403, {"error": "not this server's host"})
        return self.get()

    def do_POST(self) -> None:
        if not (self.ours() and self.token and self.headers.get("X-Token") == self.token):
            return self.send_json(403, {"error": "refused: not this page"})
        return self.post()

    def log_message(self, format: str, *args: Any) -> None:
        return  # no request log: the console stays quiet

    def ours(self) -> bool:
        """Whether the request names this server as its host and no other page sent it."""
        here = f"{HOST}:{self.connection.getsockname()[1]}"
        return self.headers.get("Host") == here and self.headers.get("Origin") in (None, f"http://{here}")

    def send(self, code: int, body: bytes, kind: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, code: int, doc: JsonObject) -> None:
        self.send(code, common.json_dumps(doc).encode("ascii"), "application/json")

    def body(self, limit: int) -> Any:
        """The POST's JSON value, at most `limit` bytes of it read (ValueError: not JSON)."""
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(min(n, limit)) or b"null")


def serve(page: type[Page], port: int = 0) -> ThreadingHTTPServer:
    """The server bound to 127.0.0.1 (port 0: a free one), not yet serving."""
    return ThreadingHTTPServer((HOST, port), page)


def url(server: ThreadingHTTPServer) -> str:
    return f"http://{HOST}:{server.server_address[1]}/"


def run(server: ThreadingHTTPServer, command: str) -> None:
    """The server until Ctrl-C, its address named on stderr first."""
    print(f"{command}: serving {url(server)} (Ctrl-C stops)", flush=True, file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
