import json

import pytest

from lunchtrain.service import Bot, CardClick, Incoming
from lunchtrain.store import CANCELLED, LAUNCHED, Store

from conftest import DM, GROUP, KIM, LEE, PARK, TZ, FakeLark, make_cfg, say


def click(env, who, value, chat=GROUP, form=None):
    return env.bot.on_card(CardClick(who, "om_card", chat, value, form or {}))


def last_train(env):
    return env.store.open_trains()[-1]


def texts(env):
    return [c[2] for c in env.lark.of("reply_text")]


# ---- a command that says everything ----

def test_a_command_in_a_group_posts_the_card_in_that_group(env):
    say(env, "@_user_1 /lunchtrain 두레미담에서 12:00에")
    (kind, chat, card), = env.lark.of("send_card")
    train = last_train(env)
    assert chat == GROUP and train.chat_id == GROUP and train.issuer == KIM and train.place == "두레미담"
    assert train.passengers == (KIM,) and train.message_id == "om_1"
    assert "두레미담 12:00 출발" in card["header"]["title"]["content"]
    assert texts(env) == []  # the card is the answer


def test_the_reminder_is_set_before_the_departure(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    assert t.launch_at - t.remind_at == 5 * 60 and not t.reminded


def test_a_dm_posts_in_the_default_group_and_tells_the_person(env):
    env.store.set_setting("default_chat", GROUP)
    say(env, "/lunchtrain 두레미담 12:00", chat=DM, kind="p2p")
    (_, chat, _), = env.lark.of("send_card")
    assert chat == GROUP and last_train(env).chat_id == GROUP
    assert "그룹방에 올렸어요" in texts(env)[0]


def test_a_dm_without_a_default_group_explains_what_to_do(env):
    say(env, "/lunchtrain 두레미담 12:00", chat=DM, kind="p2p")
    assert env.lark.of("send_card") == [] and env.store.open_trains() == []
    assert "/lunchtrain 여기" in texts(env)[0]


def test_the_env_chat_id_is_the_fallback_default():
    lark, store = FakeLark(), Store(":memory:")
    from conftest import Clock
    from datetime import datetime
    bot = Bot(make_cfg(default_chat_id="oc_env"), store, lark, clock=Clock(datetime(2026, 12, 1, 11, 0, tzinfo=TZ)))
    bot.on_message(Incoming("m1", DM, "p2p", KIM, "/lunchtrain 두레미담 12:00"))
    assert lark.of("send_card")[0][1] == "oc_env"


def test_a_time_that_has_passed_is_refused(env):
    say(env, "/lunchtrain 두레미담 10:30")
    assert env.store.open_trains() == [] and "이미 지난 시각" in texts(env)[0] and "11:00" in texts(env)[0]


def test_a_train_leaving_this_minute_is_refused_too(env):
    say(env, "/lunchtrain 두레미담 11:00")
    assert env.store.open_trains() == []


def test_a_train_leaving_in_two_minutes_gets_no_reminder_but_still_leaves(env):
    say(env, "/lunchtrain 두레미담 11:02")
    t = last_train(env)
    assert t.reminded  # 5 minutes before is already past
    env.bot.tick()
    assert env.lark.of("reply_text") == []
    env.clock.advance(3)
    env.bot.tick()
    assert env.store.get(t.id).status == LAUNCHED


def test_only_three_trains_at_a_time_per_chat(env):
    for hour in (12, 13, 14):
        say(env, f"/lunchtrain 두레미담 {hour}:00")
    assert len(env.store.open_trains()) == 3
    say(env, "/lunchtrain 두레미담 15:00")
    assert len(env.store.open_trains()) == 3 and "이미 3대" in texts(env)[-1]
    say(env, "/lunchtrain 두레미담 15:00", chat="oc_other")  # another chat is not affected
    assert len(env.store.open_trains()) == 4


def test_when_lark_cannot_post_the_card_nothing_is_left_behind(env):
    env.lark.fail_send = True
    say(env, "/lunchtrain 두레미담 12:00")
    assert env.store.open_trains() == [] and "카드를 올리지 못했어요" in texts(env)[0]


def test_the_same_event_delivered_twice_is_handled_once(env):
    say(env, "/lunchtrain 두레미담 12:00", mid="evt_1")
    say(env, "/lunchtrain 두레미담 12:00", mid="evt_1")
    assert len(env.store.open_trains()) == 1


def test_other_text_gets_the_help_and_a_bad_time_gets_the_example(env):
    say(env, "안녕", chat=DM, kind="p2p")
    assert "사용법" in texts(env)[0]
    say(env, "/lunchtrain 두레미담 25:00")
    assert "12:00" in texts(env)[1] and env.store.open_trains() == []


# ---- the form ----

def test_a_bare_command_answers_with_the_form(env):
    mid = say(env, "/lunchtrain")
    (kind, target, card), = env.lark.of("reply_card")
    assert target == mid and card["body"]["elements"][1]["tag"] == "form"
    assert env.store.open_trains() == []
    submit = card["body"]["elements"][1]["elements"][-1]
    assert submit["behaviors"][0]["value"] == {"a": "create", "o": KIM, "c": "g"}


def test_the_form_submitted_by_its_owner_posts_the_train_and_replaces_the_form(env):
    value = {"a": "create", "o": KIM, "c": "g"}
    reply = click(env, KIM, value, form={"place": "두레미담", "place_other": "", "time": "12:30"})
    assert reply.kind == "success" and "올렸어요" in reply.toast
    assert "기차를 올렸어요" in reply.card["header"]["title"]["content"]
    t = last_train(env)
    assert (t.place, t.chat_id, t.issuer) == ("두레미담", GROUP, KIM)
    assert env.lark.of("send_card")[0][1] == GROUP


def test_a_free_text_place_wins_over_the_list(env):
    value = {"a": "create", "o": KIM, "c": "g"}
    click(env, KIM, value, form={"place": "두레미담", "place_other": "카페 모모", "time": "12:00"})
    assert last_train(env).place == "카페 모모"


def test_a_form_from_a_dm_posts_in_the_default_group(env):
    env.store.set_setting("default_chat", GROUP)
    value = {"a": "create", "o": KIM, "c": "p"}
    click(env, KIM, value, chat=DM, form={"place": "301동식당", "time": "12:00"})
    assert last_train(env).chat_id == GROUP


@pytest.mark.parametrize(
    "form, who, word",
    [
        ({"place": "", "place_other": "", "time": "12:00"}, KIM, "식당"),
        ({"place": "두레미담", "time": ""}, KIM, "시각"),
        ({"place": "두레미담", "time": "99:99"}, KIM, "시각"),
        ({"place": "두레미담", "time": "10:00"}, KIM, "이미 지난"),
        ({"place": "두레미담", "time": "12:00"}, LEE, "연 사람"),  # somebody else's form
    ],
)
def test_a_bad_form_warns_and_keeps_the_form(env, form, who, word):
    reply = click(env, who, {"a": "create", "o": KIM, "c": "g"}, form=form)
    assert reply.kind == "warning" and word in reply.toast and reply.card is None
    assert env.store.open_trains() == []


def test_the_time_may_come_with_a_zone_from_the_picker(env):
    click(env, KIM, {"a": "create", "o": KIM, "c": "g"}, form={"place": "두레미담", "time": "12:00 +0900"})
    assert last_train(env).launch_at % 86400 == (12 - 9) * 3600  # 12:00 in Seoul is 03:00 UTC


# ---- the buttons ----

def test_join_adds_the_person_and_returns_the_new_card(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    reply = click(env, LEE, {"a": "join", "t": t.id})
    assert (reply.kind, reply.toast) == ("success", "탑승했어요 🚂")
    assert env.store.get(t.id).passengers == (KIM, LEE)
    assert "탑승자 2명" in json.dumps(reply.card, ensure_ascii=False)


def test_joining_twice_says_so_and_changes_nothing(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    assert click(env, KIM, {"a": "join", "t": t.id}).kind == "info"
    assert env.store.get(t.id).passengers == (KIM,)


def test_leave_removes_a_passenger_but_the_issuer_must_cancel(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    click(env, LEE, {"a": "join", "t": t.id})
    assert click(env, LEE, {"a": "leave", "t": t.id}).toast == "하차했어요."
    assert click(env, LEE, {"a": "leave", "t": t.id}).kind == "info"  # not aboard any more
    issuer = click(env, KIM, {"a": "leave", "t": t.id})
    assert issuer.kind == "warning" and "취소" in issuer.toast
    assert env.store.get(t.id).passengers == (KIM,)


def test_only_the_issuer_cancels_and_the_passengers_are_told(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    click(env, LEE, {"a": "join", "t": t.id})
    refused = click(env, LEE, {"a": "cancel", "t": t.id})
    assert refused.kind == "warning" and env.store.get(t.id).status == "open"
    done = click(env, KIM, {"a": "cancel", "t": t.id})
    assert done.kind == "success" and env.store.get(t.id).status == CANCELLED
    assert "취소됐어요" in done.card["header"]["title"]["content"]
    (msg,) = texts(env)
    assert f'user_id="{LEE}"' in msg and "Lee" in msg and f'user_id="{KIM}"' not in msg


def test_a_button_on_a_finished_train_shows_the_final_card(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    env.clock.advance(61)
    env.bot.tick()
    reply = click(env, LEE, {"a": "join", "t": t.id})
    assert reply.kind == "info" and "이미 출발" in reply.toast
    assert env.store.get(t.id).passengers == (KIM,)
    assert reply.card["header"]["template"] == "grey"


def test_an_unknown_button_or_train_is_harmless(env):
    assert click(env, KIM, {"a": "dance"}).kind == "info"
    assert click(env, KIM, {"a": "join", "t": 999}).kind == "info"
    assert click(env, KIM, {"a": "join", "t": "x"}).kind == "info"
    assert click(env, KIM, {}).kind == "info"


# ---- the default group ----

def test_here_sets_the_default_group(env):
    say(env, "/lunchtrain 여기")
    assert env.store.get_setting("default_chat") == GROUP and "정했어요" in texts(env)[0]


def test_here_in_a_dm_is_refused(env):
    say(env, "/lunchtrain 여기", chat=DM, kind="p2p")
    assert env.store.get_setting("default_chat") == ""


def test_here_is_for_admins_when_there_are_admins():
    lark, store = FakeLark(), Store(":memory:")
    bot = Bot(make_cfg(admin_open_ids=frozenset({KIM})), store, lark)
    bot.on_message(Incoming("m1", GROUP, "group", LEE, "/lunchtrain 여기"))
    assert store.get_setting("default_chat") == "" and "관리자" in lark.of("reply_text")[0][2]
    bot.on_message(Incoming("m2", GROUP, "group", KIM, "/lunchtrain 여기"))
    assert store.get_setting("default_chat") == GROUP


# ---- the clock ----

def test_the_reminder_goes_once_to_the_passengers_by_name(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    click(env, LEE, {"a": "join", "t": t.id})
    env.clock.advance(54)  # 11:54, six minutes before
    env.bot.tick()
    assert env.lark.of("reply_text") == []
    env.clock.advance(1)  # 11:55
    env.bot.tick()
    env.bot.tick()
    (_, target, text), = env.lark.of("reply_text")
    assert target == t.message_id and "5분 뒤" in text and "Kim" in text and "Lee" in text and PARK not in text


def test_the_train_leaves_on_time_and_its_card_is_closed(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    env.clock.advance(59)
    env.bot.tick()
    assert env.store.get(t.id).status == "open"
    env.clock.advance(1)
    env.bot.tick()
    assert env.store.get(t.id).status == LAUNCHED
    (_, mid, card), = env.lark.of("update_card")
    assert mid == t.message_id and card["header"]["template"] == "grey"
    assert any("출발합니다" in x for x in texts(env))
    env.bot.tick()
    assert len(env.lark.of("update_card")) == 1  # only once


def test_a_train_that_left_while_the_bot_was_down_is_closed_quietly(env):
    say(env, "/lunchtrain 두레미담 12:00")
    t = last_train(env)
    env.clock.advance(120)  # 13:00, an hour late
    env.bot.tick()
    assert env.store.get(t.id).status == LAUNCHED
    assert len(env.lark.of("update_card")) == 1 and texts(env) == []


def test_a_restart_remembers_the_trains_and_does_not_remind_twice(tmp_path):
    from conftest import Clock
    from datetime import datetime
    path, lark = str(tmp_path / "db.sqlite3"), FakeLark()
    clock = Clock(datetime(2026, 12, 1, 11, 0, tzinfo=TZ))
    first = Bot(make_cfg(), Store(path), lark, clock=clock)
    first.on_message(Incoming("m1", GROUP, "group", KIM, "/lunchtrain 두레미담 12:00"))
    clock.advance(55)
    first.tick()
    assert len(lark.of("reply_text")) == 1

    again = Bot(make_cfg(), Store(path), lark, clock=clock)  # the container restarted
    again.tick()
    assert len(lark.of("reply_text")) == 1  # the reminder is not repeated
    clock.advance(5)
    again.tick()
    assert [c[0] for c in lark.calls[-2:]] == ["update_card", "reply_text"]  # it still leaves


def test_one_failing_message_does_not_stop_the_others(env):
    say(env, "/lunchtrain 두레미담 12:00")
    say(env, "/lunchtrain 301동식당 12:00")
    first, second = env.store.open_trains()
    env.lark.fail_reply_for.add(first.message_id)
    env.clock.advance(61)
    env.bot.tick()
    assert env.store.get(first.id).status == LAUNCHED and env.store.get(second.id).status == LAUNCHED
    assert any(t[1] == second.message_id for t in env.lark.of("reply_text"))


def test_the_scheduler_ticks_until_stopped_and_writes_the_heartbeat(env, tmp_path):
    import threading
    env.bot.cfg = make_cfg(heartbeat_path=str(tmp_path / "beat"))
    stop = threading.Event()
    done = threading.Thread(target=env.bot.run_scheduler, args=(stop, 0.01))
    done.start()
    for _ in range(100):
        if (tmp_path / "beat").exists():
            break
        stop.wait(0.02)
    stop.set()
    done.join(2)
    assert (tmp_path / "beat").exists() and not done.is_alive()
