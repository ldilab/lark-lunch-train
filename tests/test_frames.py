"""Frames as the persistent connection delivers them, through the SDK's own handler: what is answered,
and what is written to the log (the SDK itself logs nothing about them)."""

import asyncio
import base64
import json
import logging

from lark_oapi.ws.pb.pbbp2_pb2 import Frame

from lunchtrain.app import LoggingClient, build_handler

from conftest import GROUP, KIM, LEE
from test_app import InlinePool, card_event, message_event


def frame(payload: bytes, kind: str = "event") -> Frame:
    f = Frame()
    f.SeqID, f.LogID, f.service, f.method = 1, 1, 1, 1
    for key, value in (("message_id", "mid1"), ("trace_id", "trace-1"), ("sum", "1"), ("seq", "0"), ("type", kind)):
        header = f.headers.add()
        header.key, header.value = key, value
    f.payload = payload
    return f


def deliver(env, payload: bytes, kind: str = "event"):
    """The answer frames the bot wrote back for one frame from Lark, decoded."""
    client = LoggingClient("app", "secret", event_handler=build_handler(env.bot, InlinePool()))
    written = []

    async def capture(data):
        written.append(data)

    client._write_message = capture
    asyncio.run(client._handle_data_frame(frame(payload, kind)))
    answers = []
    for raw in written:
        out = Frame()
        out.ParseFromString(raw)
        resp = json.loads(out.payload)
        answers.append((resp["code"], json.loads(base64.b64decode(resp["data"])) if resp.get("data") else None))
    return answers


def make_train(env):
    env.bot.on_message(__import__("lunchtrain.service", fromlist=["Incoming"]).Incoming("m0", GROUP, "group", KIM, "/lunchtrain 두레미담 12:00"))
    return env.store.open_trains()[0]


def test_a_button_press_is_answered_and_logged(env, caplog):
    caplog.set_level(logging.INFO, logger="lunchtrain")
    train = make_train(env)
    [(code, data)] = deliver(env, card_event({"a": "leave", "t": train.id}, operator=KIM))
    assert code == 200 and data["toast"]["type"] == "warning" and "card" not in data  # the issuer cannot leave
    [(code, data)] = deliver(env, card_event({"a": "join", "t": train.id}, operator=LEE))
    assert code == 200 and data["toast"]["content"] == "탑승했어요 🚂" and data["card"]["type"] == "raw"
    [(code, data)] = deliver(env, card_event({"a": "cancel", "t": train.id}, operator=KIM))
    assert code == 200 and "취소됐어요" in data["card"]["data"]["header"]["title"]["content"]
    log = caplog.text
    assert log.count("lark frame: type=event trace=trace-1") == 3
    assert f"button leave (train {train.id}) pressed by ou_kim…" in log
    assert "answered warning" in log and "answered success: 탑승했어요 🚂 + new card" in log


def test_a_message_is_acknowledged_and_logged_without_its_text(env, caplog):
    caplog.set_level(logging.INFO, logger="lunchtrain")
    [(code, data)] = deliver(env, message_event("@_user_1 /lunchtrain 두레미담 12:00"))
    assert code == 200 and data is None
    assert "message in a group chat from ou_kim…" in caplog.text
    assert "/lunchtrain" not in caplog.text  # the message itself is not kept in the log (only the train it made)
    assert len(env.store.open_trains()) == 1


def test_a_legacy_card_frame_is_called_out_because_the_sdk_drops_it(env, caplog):
    caplog.set_level(logging.INFO, logger="lunchtrain")
    assert deliver(env, b"{}", kind="card") == []  # no answer: the SDK ignores it
    assert "lark frame: type=card" in caplog.text
    assert "legacy 'card' frame" in caplog.text and "card.action.trigger" in caplog.text
