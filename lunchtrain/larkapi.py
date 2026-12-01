"""The Lark calls the bot makes, on top of the official `lark-oapi` client (which keeps the tenant
token fresh and retries nothing silently). Every call has a timeout; a failed call raises LarkError."""

from __future__ import annotations

import json

import lark_oapi as lark
from lark_oapi.api.contact.v3 import GetUserRequest
from lark_oapi.api.im.v1 import (
    CreateMessageRequest,
    CreateMessageRequestBody,
    PatchMessageRequest,
    PatchMessageRequestBody,
    ReplyMessageRequest,
    ReplyMessageRequestBody,
)

from .config import Config


class LarkError(RuntimeError):
    def __init__(self, what: str, code: int, msg: str) -> None:
        super().__init__(f"{what}: {code} {msg}")
        self.code = code


def _dump(card: dict) -> str:
    return json.dumps(card, ensure_ascii=False)


class LarkApi:
    def __init__(self, client: lark.Client) -> None:
        self._client = client

    @classmethod
    def from_config(cls, cfg: Config) -> "LarkApi":
        client = (
            lark.Client.builder()
            .app_id(cfg.app_id)
            .app_secret(cfg.app_secret)
            .domain(cfg.domain)
            .timeout(10)
            .log_level(lark.LogLevel.WARNING)
            .build()
        )
        return cls(client)

    @staticmethod
    def _ok(resp, what: str):
        if not resp.success():
            raise LarkError(what, resp.code, resp.msg)
        return resp

    def send_card(self, chat_id: str, card: dict) -> str:
        body = CreateMessageRequestBody.builder().receive_id(chat_id).msg_type("interactive").content(_dump(card)).build()
        req = CreateMessageRequest.builder().receive_id_type("chat_id").request_body(body).build()
        return self._ok(self._client.im.v1.message.create(req), "send card").data.message_id

    def _reply(self, message_id: str, msg_type: str, content: str) -> str:
        body = ReplyMessageRequestBody.builder().msg_type(msg_type).content(content).build()
        req = ReplyMessageRequest.builder().message_id(message_id).request_body(body).build()
        return self._ok(self._client.im.v1.message.reply(req), f"reply {msg_type}").data.message_id

    def reply_card(self, message_id: str, card: dict) -> str:
        return self._reply(message_id, "interactive", _dump(card))

    def reply_text(self, message_id: str, text: str) -> str:
        return self._reply(message_id, "text", json.dumps({"text": text}, ensure_ascii=False))

    def update_card(self, message_id: str, card: dict) -> None:
        body = PatchMessageRequestBody.builder().content(_dump(card)).build()
        req = PatchMessageRequest.builder().message_id(message_id).request_body(body).build()
        self._ok(self._client.im.v1.message.patch(req), "update card")

    def open_id_by_union(self, union_id: str) -> str | None:
        """This app's open_id of a person known by their union_id (the same in every app of the tenant)."""
        req = GetUserRequest.builder().user_id(union_id).user_id_type("union_id").build()
        resp = self._ok(self._client.contact.v3.user.get(req), "get user by union_id")
        return (resp.data.user.open_id or None) if resp.data and resp.data.user else None

    def user_name(self, open_id: str) -> str:
        req = GetUserRequest.builder().user_id(open_id).user_id_type("open_id").build()
        resp = self._ok(self._client.contact.v3.user.get(req), "get user")
        return (resp.data.user.name or "") if resp.data and resp.data.user else ""
