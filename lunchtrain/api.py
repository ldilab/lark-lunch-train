"""A small internal HTTP API, so the dashboard can post a train for somebody.

    POST /api/trains   Authorization: Bearer <LUNCH_API_TOKEN>
    {"place": "두레미담", "at": "12:30", "issuerUnionId": "on_…", "chat": "oc_…" (optional)}

The person is given by their union_id, which is the same in every app of the tenant (open_id is not),
so the bot can find its own open_id for them. The reply is the HTTP status of `Bot.issue_for` and a JSON
body ({"id", "chat", "messageId", …} or {"error": "…for the person…"}).

Nothing is published on the host: the dashboard reaches it on the docker network. The token is still
required, and the chats it may post to are limited (LUNCH_API_CHATS).
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import threading
from datetime import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .service import Bot

log = logging.getLogger("lunchtrain")

MAX_BODY = 4096
MAX_MENU = 600  # characters of menu on a card
_HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_at(value: object) -> time | None:
    match = _HHMM.match(str(value or "").strip())
    if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
        return None
    return time(int(match.group(1)), int(match.group(2)))


def make_server(bot: Bot, token: str, host: str, port: int) -> ThreadingHTTPServer:
    expected = f"Bearer {token}".encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "lunchtrain"
        timeout = 10  # a client that stalls is dropped

        def log_message(self, format, *args):  # noqa: A002 - the stdlib's name
            log.debug("api: " + format, *args)

        def _send(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/health":
                self._send(200, {"ok": True})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/api/trains":
                return self._send(404, {"error": "not found"})
            if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected):
                log.warning("api: a request with a wrong token")
                return self._send(401, {"error": "unauthorized"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_BODY:
                return self._send(400, {"error": "body missing or too large"})
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                return self._send(400, {"error": "body is not JSON"})
            if not isinstance(body, dict):
                return self._send(400, {"error": "body must be an object"})
            place = str(body.get("place") or "").strip()
            at = parse_at(body.get("at"))
            if not place or len(place) > 30:
                return self._send(400, {"error": "식당 이름이 올바르지 않아요."})
            if at is None:
                return self._send(400, {"error": "출발 시각이 올바르지 않아요. 예: 12:30"})
            menu = body.get("menu") or ""
            if not isinstance(menu, str):
                return self._send(400, {"error": "menu must be text"})
            menu = menu.strip()
            if len(menu) > MAX_MENU:
                menu = menu[: MAX_MENU - 1] + "…"
            status, out = bot.issue_for(
                str(body.get("chat") or "").strip(), place, at, str(body.get("issuerUnionId") or "").strip(), menu
            )
            self._send(status, out)

    return ThreadingHTTPServer((host, port), Handler)


def start_api(bot: Bot, token: str, host: str, port: int) -> ThreadingHTTPServer:
    server = make_server(bot, token, host, port)
    threading.Thread(target=server.serve_forever, daemon=True, name="api").start()
    log.info("internal API on %s:%s", host, port)
    return server
