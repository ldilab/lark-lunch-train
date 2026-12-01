"""The wiring: Lark's event JSON → the SDK's dispatcher → our handlers → the response Lark gets back.

The payloads follow Lark's documented event shapes (schema 2.0); the dispatcher is the one the
persistent connection uses, so this also fails if the SDK stops parsing them.
"""

import json

import lark_oapi as lark

from lunchtrain.app import build_handler, to_click, to_incoming, to_response
from lunchtrain.service import CardReply

from conftest import DM, GROUP, KIM, LEE


class InlinePool:
    def submit(self, fn, *args):
        fn(*args)


def header(event_type):
    return {"event_id": "ev_1", "event_type": event_type, "token": "", "create_time": "1", "tenant_key": "t", "app_id": "app"}


def message_event(text, chat_id=GROUP, chat_type="group", sender=KIM, message_type="text", sender_type="user"):
    return json.dumps(
        {
            "schema": "2.0",
            "header": header("im.message.receive_v1"),
            "event": {
                "sender": {"sender_id": {"open_id": sender, "union_id": "", "user_id": ""}, "sender_type": sender_type, "tenant_key": "t"},
                "message": {
                    "message_id": "om_in_1", "chat_id": chat_id, "chat_type": chat_type, "message_type": message_type,
                    "create_time": "1", "content": json.dumps({"text": text}, ensure_ascii=False),
                    "mentions": [{"key": "@_user_1", "id": {"open_id": "ou_bot"}, "name": "lunchtrain", "tenant_key": "t"}],
                },
            },
        },
        ensure_ascii=False,
    ).encode()


def card_event(value, form=None, operator=LEE, chat=GROUP):
    return json.dumps(
        {
            "schema": "2.0",
            "header": header("card.action.trigger"),
            "event": {
                "operator": {"open_id": operator, "user_id": "", "union_id": "", "tenant_key": "t"},
                "token": "c-1",
                "action": {"value": value, "tag": "button", "form_value": form or {}, "name": "submit"},
                "host": "im_message",
                "delivery_type": "url_verification",
                "context": {"url": "", "preview_token": "", "open_message_id": "om_card", "open_chat_id": chat},
            },
        },
        ensure_ascii=False,
    ).encode()


def wire(response):
    """What the persistent connection sends back: the SDK's own serialization."""
    return json.loads(lark.JSON.marshal(response))


def handler(env):
    return build_handler(env.bot, InlinePool())


def test_a_group_message_through_the_dispatcher_posts_the_train(env):
    result = handler(env)._do_without_validation(message_event("@_user_1 /lunchtrain 두레미담 12:00"))
    assert result is None  # the event is just acknowledged
    train = env.store.open_trains()[0]
    assert (train.chat_id, train.issuer, train.place) == (GROUP, KIM, "두레미담")


def test_a_dm_message_is_read_as_a_dm(env):
    env.store.set_setting("default_chat", GROUP)
    handler(env)._do_without_validation(message_event("/lunchtrain 두레미담 12:00", chat_id=DM, chat_type="p2p"))
    assert env.store.open_trains()[0].chat_id == GROUP and "그룹방에 올렸어요" in env.lark.of("reply_text")[0][2]


def test_messages_that_are_not_text_from_people_are_ignored(env):
    h = handler(env)
    h._do_without_validation(message_event("/lunchtrain 두레미담 12:00", message_type="image"))
    h._do_without_validation(message_event("/lunchtrain 두레미담 12:00", sender_type="app"))
    assert env.lark.calls == [] and env.store.open_trains() == []


def test_a_button_press_answers_with_a_toast_and_the_new_card(env):
    h = handler(env)
    h._do_without_validation(message_event("/lunchtrain 두레미담 12:00"))
    train = env.store.open_trains()[0]
    response = h._do_without_validation(card_event({"a": "join", "t": train.id}))
    body = wire(response)
    assert body["toast"] == {"type": "success", "content": "탑승했어요 🚂"}
    assert body["card"]["type"] == "raw" and body["card"]["data"]["schema"] == "2.0"
    assert "탑승자 2명" in json.dumps(body["card"]["data"], ensure_ascii=False)
    assert env.store.get(train.id).passengers == (KIM, LEE)


def test_a_form_submit_reaches_the_bot_with_its_values(env):
    h = handler(env)
    value = {"a": "create", "o": LEE, "c": "g"}
    h._do_without_validation(card_event(value, form={"place": "301동식당", "place_other": "", "time": "12:30"}))
    t = env.store.open_trains()[0]
    assert (t.place, t.issuer, t.chat_id) == ("301동식당", LEE, GROUP)


def test_an_error_inside_a_handler_still_answers_the_button(env):
    env.bot.store = None  # break the bot
    response = handler(env)._do_without_validation(card_event({"a": "join", "t": 1}))
    body = wire(response)
    assert body["toast"]["type"] == "error" and "card" not in body


def test_a_failing_message_tells_the_person(env):
    env.bot.store = None
    handler(env)._do_without_validation(message_event("/lunchtrain 두레미담 12:00"))
    assert "문제가 생겼어요" in env.lark.of("reply_text")[0][2]


def test_the_response_without_a_card_has_only_the_toast():
    body = wire(to_response(CardReply("info", "hi")))
    assert body == {"toast": {"type": "info", "content": "hi"}}
