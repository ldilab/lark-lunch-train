"""Connects to Lark over the persistent connection (no public URL, no port) and runs the bot."""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import lark_oapi as lark
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTrigger, P2CardActionTriggerResponse
from lark_oapi.ws.client import _get_by_key
from lark_oapi.ws.const import HEADER_TRACE_ID, HEADER_TYPE

from . import __version__
from .config import Config
from .api import start_api
from .larkapi import LarkApi
from .service import Bot, CardClick, CardReply, Incoming
from .store import Store

log = logging.getLogger("lunchtrain")

KEEP_DAYS = 30


def to_incoming(data: P2ImMessageReceiveV1) -> Incoming | None:
    """A text message from a person, or None for anything the bot ignores."""
    event = data.event
    if event is None or event.message is None or event.sender is None:
        return None
    msg, sender = event.message, event.sender
    if msg.message_type != "text" or (sender.sender_type or "user") != "user":
        return None
    try:
        text = str(json.loads(msg.content or "{}").get("text", ""))
    except (ValueError, AttributeError):
        return None
    open_id = sender.sender_id.open_id if sender.sender_id else ""
    if not (msg.message_id and msg.chat_id and open_id):
        return None
    return Incoming(msg.message_id, msg.chat_id, msg.chat_type or "p2p", open_id, text)


def to_click(data: P2CardActionTrigger) -> CardClick:
    event = data.event
    action = event.action
    return CardClick(
        operator=event.operator.open_id or "",
        message_id=(event.context.open_message_id if event.context else "") or "",
        chat_id=(event.context.open_chat_id if event.context else "") or "",
        value=dict(action.value or {}) if action else {},
        form=dict(action.form_value or {}) if action else {},
    )


def to_response(reply: CardReply) -> P2CardActionTriggerResponse:
    body: dict = {"toast": {"type": reply.kind, "content": reply.toast}}
    if reply.card is not None:
        body["card"] = {"type": "raw", "data": reply.card}
    return P2CardActionTriggerResponse(body)


def build_handler(bot: Bot, pool: ThreadPoolExecutor) -> lark.EventDispatcherHandler:
    """Messages are answered on a worker thread (Lark only needs the event acknowledged); a button
    press must be answered with the new card within three seconds, so it is handled right here."""

    def work(msg: Incoming) -> None:
        try:
            bot.on_message(msg)
        except Exception:  # noqa: BLE001
            log.exception("message %s failed", msg.message_id)
            try:
                bot.lark.reply_text(msg.message_id, "처리 중에 문제가 생겼어요. 잠시 뒤에 다시 해 주세요.")
            except Exception:  # noqa: BLE001
                pass

    def on_message(data: P2ImMessageReceiveV1) -> None:
        msg = to_incoming(data)
        if msg is None:
            log.info("message ignored (not a text from a person)")
            return
        log.info("message in a %s chat from %s…", msg.chat_type, msg.sender[:9])  # the text is not logged
        pool.submit(work, msg)

    def on_card(data: P2CardActionTrigger) -> P2CardActionTriggerResponse:
        try:
            click = to_click(data)
            log.info("button %s (train %s) pressed by %s…", click.value.get("a"), click.value.get("t", "-"), click.operator[:9])
            reply = bot.on_card(click)
            log.info("  answered %s: %s%s", reply.kind, reply.toast, " + new card" if reply.card else "")
        except Exception:  # noqa: BLE001
            log.exception("card action failed")
            reply = CardReply("error", "처리 중에 문제가 생겼어요. 잠시 뒤에 다시 눌러 주세요.")
        return to_response(reply)

    return (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message)
        .register_p2_card_action_trigger(on_card)
        .build()
    )


class LoggingClient(lark.ws.Client):
    """The SDK says nothing about what arrives. A button press that never reaches the bot (a console
    setting) then looks exactly like one that was answered, so every frame is noted here, and a legacy
    "card" frame, which this SDK version drops without an answer, is called out."""

    async def _handle_data_frame(self, frame) -> None:
        try:
            kind = _get_by_key(frame.headers, HEADER_TYPE)
            log.info("lark frame: type=%s trace=%s", kind, _get_by_key(frame.headers, HEADER_TRACE_ID))
            if kind == "card":
                log.warning(
                    "lark sent a legacy 'card' frame; the SDK ignores it, so the button gets no answer. "
                    "Check the card callback version in the developer console (it must be card.action.trigger)."
                )
        except Exception:  # noqa: BLE001 - logging must never break the connection
            pass
        await super()._handle_data_frame(frame)


def main() -> None:
    cfg = Config.from_env()
    logging.basicConfig(level=cfg.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    store = Store(cfg.db_path)
    store.purge(int(time.time()) - KEEP_DAYS * 86400)
    bot = Bot(cfg, store, LarkApi.from_config(cfg))
    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="msg")
    handler = build_handler(bot, pool)

    stop = threading.Event()
    threading.Thread(target=bot.run_scheduler, args=(stop,), daemon=True, name="scheduler").start()
    if cfg.api_token:
        start_api(bot, cfg.api_token, "0.0.0.0", cfg.api_port)  # inside the container; no port is published
    log.info(
        "lunchtrain %s up: %s, %d open train(s), default chat %s",
        __version__, cfg.domain, len(store.open_trains()), bot.default_chat() or "-",
    )
    client = LoggingClient(
        cfg.app_id, cfg.app_secret, event_handler=handler, domain=cfg.domain, log_level=lark.LogLevel.INFO
    )
    try:
        client.start()  # blocks, reconnects by itself
    finally:
        stop.set()
        store.close()
