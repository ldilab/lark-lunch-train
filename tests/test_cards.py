import json
from datetime import datetime, time

from lunchtrain import cards
from lunchtrain.config import DEFAULT_PLACES
from lunchtrain.store import CANCELLED, LAUNCHED, OPEN, Train

from conftest import KIM, LEE, TZ

LAUNCH = int(datetime(2026, 12, 1, 12, 0, tzinfo=TZ).timestamp())


def train(status=OPEN, riders=(KIM,)):
    return Train(7, "oc_g", "om_1", KIM, "두레미담", LAUNCH, LAUNCH - 300, False, status, tuple(riders))


def walk(node):
    """Every dict in the card, depth first."""
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def buttons(card):
    return [n for n in walk(card) if n.get("tag") == "button"]


def callbacks(card):
    return [b["behaviors"][0]["value"] for b in buttons(card)]


def test_the_open_train_card_has_its_three_buttons_and_the_riders():
    card = cards.train_card(train(riders=(KIM, LEE)), TZ)
    assert card["schema"] == "2.0" and card["header"]["template"] == "blue"
    assert "두레미담 12:00 출발" in card["header"]["title"]["content"]
    assert [b["text"]["content"] for b in buttons(card)] == ["탑승", "하차", "취소"]
    assert callbacks(card) == [{"a": "join", "t": 7}, {"a": "leave", "t": 7}, {"a": "cancel", "t": 7}]
    text = json.dumps(card, ensure_ascii=False)
    assert "탑승자 2명" in text and f"<at id={KIM}></at>" in text and f"<at id={LEE}></at>" in text


def test_a_train_that_left_or_was_cancelled_loses_its_buttons_and_turns_grey():
    for status, word in ((LAUNCHED, "출발했어요"), (CANCELLED, "취소됐어요")):
        card = cards.train_card(train(status), TZ)
        assert buttons(card) == [] and card["header"]["template"] == "grey"
        assert word in card["header"]["title"]["content"]


MENU = "셀프코너 7,000\n뼈없는감자탕 · 순살지코바닭구이*치즈떡사리 · 포크마크니커리"


def test_the_menu_is_on_the_card_as_plain_text_and_stays_after_it_closes():
    for status in (OPEN, LAUNCHED, CANCELLED):
        card = cards.train_card(Train(7, "oc_g", "om_1", KIM, "두레미담", LAUNCH, LAUNCH - 300, False, status, (KIM,), MENU), TZ)
        plain = [n for n in walk(card) if n.get("tag") == "div"]
        assert [n["text"]["content"] for n in plain] == [MENU] and plain[0]["text"]["tag"] == "plain_text"
        assert "**🍽 메뉴**" in json.dumps(card, ensure_ascii=False)


def test_a_card_without_a_menu_has_no_menu_section():
    card = cards.train_card(train(), TZ)
    assert [n for n in walk(card) if n.get("tag") == "div"] == [] and "메뉴" not in json.dumps(card, ensure_ascii=False)


def test_an_empty_train_says_so():
    assert "아직 없어요" in json.dumps(cards.train_card(train(riders=()), TZ), ensure_ascii=False)


def test_the_form_has_unique_field_names_and_one_submit_button():
    card = cards.form_card(KIM, "g", DEFAULT_PLACES, now=datetime(2026, 12, 1, 9, 0, tzinfo=TZ))
    (form,) = [n for n in walk(card) if n.get("tag") == "form"]
    fields = [e["name"] for e in form["elements"]]
    assert fields == ["place", "place_other", "time", "submit"] and len(set(fields)) == 4
    submit = form["elements"][-1]
    assert submit["form_action_type"] == "submit"
    assert submit["behaviors"][0]["value"] == {"a": "create", "o": KIM, "c": "g"}
    picker = form["elements"][2]
    assert picker["tag"] == "picker_time" and picker["initial_time"] == "12:00"
    assert [o["value"] for o in form["elements"][0]["options"]] == list(DEFAULT_PLACES)


def test_the_form_is_prefilled_with_what_was_typed():
    card = cards.form_card(KIM, "p", DEFAULT_PLACES, "두레미담", time(18, 30))
    (form,) = [n for n in walk(card) if n.get("tag") == "form"]
    assert form["elements"][0]["initial_option"] == "두레미담"
    assert form["elements"][2]["initial_time"] == "18:30"
    other = cards.form_card(KIM, "p", DEFAULT_PLACES, "카페 모모")  # not in the list: goes to the free field
    (form,) = [n for n in walk(other) if n.get("tag") == "form"]
    assert "initial_option" not in form["elements"][0] and form["elements"][1]["default_value"] == "카페 모모"


def test_the_default_time_follows_the_clock():
    at = lambda h, m: cards.default_time(datetime(2026, 12, 1, h, m, tzinfo=TZ))
    assert [at(9, 0), at(11, 49)] == ["12:00", "12:00"]
    assert [at(11, 50), at(12, 10)] == ["12:00", "12:30"]  # the next half hour
    assert [at(15, 0), at(17, 49)] == ["18:00", "18:00"]
    assert at(23, 45) == "23:30"


def test_every_card_is_plain_json_and_small():
    for card in (
        cards.train_card(train(riders=[f"ou_{i}" for i in range(60)]), TZ),
        cards.form_card(KIM, "g", DEFAULT_PLACES),
        cards.notice_card("t", "x"),
    ):
        assert len(json.dumps(card, ensure_ascii=False).encode()) < 30_000  # Lark's limit is 30 KB


def test_texts_mention_the_riders_by_name():
    names = {KIM: "Kim", LEE: "Lee"}
    t = train(riders=(KIM, LEE))
    assert f'<at user_id="{LEE}">Lee</at>' in cards.reminder_text(t, TZ, 5, names)
    assert "5분 뒤" in cards.reminder_text(t, TZ, 5, names)
    assert "탑승자 2명" in cards.launch_text(t, TZ, names)
    cancel = cards.cancel_text(t, TZ, names)
    assert LEE in cancel and KIM not in cancel  # the issuer knows already
    assert cards.cancel_text(train(), TZ, names).endswith("취소됐어요.")
