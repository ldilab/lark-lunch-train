import http.client
import json
import threading
from datetime import time

import pytest

from lunchtrain.api import make_server, parse_at
from lunchtrain.service import CardClick
from lunchtrain.store import CANCELLED

from conftest import GROUP, KIM, LEE, make_cfg

TOKEN = "s3cret-token"
TEST_CHAT = "oc_test"


@pytest.fixture
def api(env):
    env.bot.cfg = make_cfg(api_chats=(GROUP, TEST_CHAT))
    server = make_server(env.bot, TOKEN, "127.0.0.1", 0)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)  # a quick shutdown
    thread.start()
    env.port = server.server_address[1]
    yield env
    server.shutdown()
    server.server_close()


def call(env, method, path, body=None, token=TOKEN, raw=None):
    conn = http.client.HTTPConnection("127.0.0.1", env.port, timeout=5)
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    data = raw if raw is not None else (json.dumps(body, ensure_ascii=False).encode() if body is not None else None)
    if data is not None:
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    out = json.loads(resp.read() or b"{}")
    conn.close()
    return resp.status, out


def order(**over):
    return {"place": "두레미담", "at": "12:30", "issuerUnionId": "on_kim", **over}


def test_a_train_is_posted_for_the_person_in_the_default_chat(api):
    status, out = call(api, "POST", "/api/trains", order())
    assert status == 201 and out["place"] == "두레미담" and out["at"] == "12:30" and out["chat"] == GROUP
    (_, chat, card), = api.lark.of("send_card")
    assert chat == GROUP and "두레미담 12:30 출발" in card["header"]["title"]["content"]
    train = api.store.get(out["id"])
    assert train.issuer == KIM and train.passengers == (KIM,) and train.message_id == out["messageId"]


def test_the_menu_goes_on_the_card_and_is_kept(api):
    menu = "셀프코너 7,000\n뼈없는감자탕 · 순살지코바닭구이*치즈떡사리"
    status, out = call(api, "POST", "/api/trains", order(menu=menu))
    assert status == 201 and api.store.get(out["id"]).menu == menu
    (_, _, card), = api.lark.of("send_card")
    assert json.dumps(menu, ensure_ascii=False)[1:-1] in json.dumps(card, ensure_ascii=False)  # the same text, JSON-escaped
    # no menu, or an empty one, is fine
    assert api.store.get(call(api, "POST", "/api/trains", order(at="13:00"))[1]["id"]).menu == ""
    assert api.store.get(call(api, "POST", "/api/trains", order(at="14:00", menu="  "))[1]["id"]).menu == ""


def test_a_menu_that_is_not_text_is_refused_and_a_long_one_is_cut(api):
    assert call(api, "POST", "/api/trains", order(menu=["a"]))[0] == 400
    assert call(api, "POST", "/api/trains", order(menu={"a": 1}))[0] == 400
    assert api.lark.calls == []
    status, out = call(api, "POST", "/api/trains", order(menu="가" * 900))
    assert status == 201 and len(api.store.get(out["id"]).menu) == 600 and api.store.get(out["id"]).menu.endswith("…")


def test_the_person_who_asked_can_cancel_it_with_the_card_button(api):
    _, out = call(api, "POST", "/api/trains", order())
    refused = api.bot.on_card(CardClick(LEE, "om_x", GROUP, {"a": "cancel", "t": out["id"]}))
    assert refused.kind == "warning"
    done = api.bot.on_card(CardClick(KIM, "om_x", GROUP, {"a": "cancel", "t": out["id"]}))
    assert done.kind == "success" and api.store.get(out["id"]).status == CANCELLED


def test_another_allowed_chat_may_be_named_and_a_foreign_one_may_not(api):
    status, out = call(api, "POST", "/api/trains", order(chat=TEST_CHAT))
    assert status == 201 and out["chat"] == TEST_CHAT and api.lark.of("send_card")[0][1] == TEST_CHAT
    status, out = call(api, "POST", "/api/trains", order(chat="oc_somewhere_else"))
    assert status == 403 and len(api.lark.of("send_card")) == 1


def test_without_the_right_token_nothing_happens(api):
    for token in (None, "", "wrong", TOKEN + "x"):
        status, _ = call(api, "POST", "/api/trains", order(), token=token)
        assert status == 401
    assert api.lark.calls == [] and api.store.open_trains() == []


@pytest.mark.parametrize(
    "body",
    [
        order(place=""),
        order(place="가" * 31),
        order(at="25:00"),
        order(at="noon"),
        order(at=""),
        order(at=None),
    ],
)
def test_a_bad_order_is_a_400_with_a_reason(api, body):
    status, out = call(api, "POST", "/api/trains", body)
    assert status == 400 and out["error"] and api.lark.calls == []


def test_a_body_that_is_not_an_object_or_too_big_is_refused(api):
    assert call(api, "POST", "/api/trains", raw=b"not json")[0] == 400
    assert call(api, "POST", "/api/trains", raw=b"[1, 2]")[0] == 400
    assert call(api, "POST", "/api/trains", raw=b"{" + b" " * 5000 + b"}")[0] == 400
    assert call(api, "POST", "/api/trains", raw=b"")[0] == 400
    assert api.lark.calls == []


def test_people_lark_cannot_find(api):
    status, out = call(api, "POST", "/api/trains", order(issuerUnionId="on_nobody"))
    assert status == 404 and "찾을 수 없어요" in out["error"]
    status, out = call(api, "POST", "/api/trains", order(issuerUnionId="boom"))
    assert status == 502
    status, out = call(api, "POST", "/api/trains", order(issuerUnionId=""))
    assert status == 400 and "union_id" in out["error"]
    assert api.lark.calls == [] and api.store.open_trains() == []


def test_a_time_that_has_passed_is_400_and_a_full_chat_is_409(api):
    status, out = call(api, "POST", "/api/trains", order(at="10:00"))
    assert status == 400 and "이미 지난 시각" in out["error"]
    for hour in ("12:00", "13:00", "14:00"):
        assert call(api, "POST", "/api/trains", order(at=hour))[0] == 201
    status, out = call(api, "POST", "/api/trains", order(at="15:00"))
    assert status == 409 and "이미 3대" in out["error"]
    assert call(api, "POST", "/api/trains", order(at="15:00", chat=TEST_CHAT))[0] == 201  # another chat is free


def test_when_lark_cannot_post_the_card_it_is_a_502_and_nothing_stays_open(api):
    api.lark.fail_send = True
    status, out = call(api, "POST", "/api/trains", order())
    assert status == 502 and "카드를 올리지 못했어요" in out["error"]
    assert api.store.open_trains() == []


def test_health_and_unknown_paths(api):
    assert call(api, "GET", "/api/health", token=None) == (200, {"ok": True})
    assert call(api, "GET", "/api/nothing")[0] == 404
    assert call(api, "POST", "/api/nothing", order())[0] == 404


def test_without_a_list_of_chats_only_the_default_group_is_allowed(api):
    api.bot.cfg = make_cfg()  # no api_chats
    assert call(api, "POST", "/api/trains", order())[0] == 503  # no default group either
    api.store.set_setting("default_chat", GROUP)
    assert call(api, "POST", "/api/trains", order())[0] == 201
    assert call(api, "POST", "/api/trains", order(chat=TEST_CHAT))[0] == 403


@pytest.mark.parametrize(
    "text, expected",
    [("12:30", time(12, 30)), ("9:05", time(9, 5)), (" 18:00 ", time(18, 0)), ("24:00", None), ("12:60", None), ("12", None), ("", None), (None, None)],
)
def test_parse_at(text, expected):
    assert parse_at(text) == expected
