from datetime import time

import pytest

from lunchtrain.parse import parse_command


@pytest.mark.parametrize(
    "text, place, at",
    [
        ("/lunchtrain 두레미담에서 12:00에 점심", "두레미담", time(12, 0)),  # the first version's format
        ("/lunchtrain 12:00에 두레미담에서 점심", "두레미담", time(12, 0)),  # either order
        ("/lunchtrain 두레미담 12시 반", "두레미담", time(12, 30)),
        ("/lunchtrain 두레미담에서 12시 5분에", "두레미담", time(12, 5)),
        ("/lunchtrain 301동 교직원식당에서 오후 6시 30분에", "301동 교직원식당", time(18, 30)),
        ("/lunchtrain 두레미담에서 저녁 6시", "두레미담", time(18, 0)),
        ("/lunchtrain 302동식당 1시", "302동식당", time(13, 0)),  # nobody has lunch at 1 a.m.
        ("/lunchtrain 두레미담 11:45", "두레미담", time(11, 45)),
        ("@_user_1 /lunchtrain 두레미담 12:00", "두레미담", time(12, 0)),  # the bot's own mention in a group
        ("/점심기차 두레미담 12:00", "두레미담", time(12, 0)),
        ("/LunchTrain 두레미담 12:00", "두레미담", time(12, 0)),
        ("/lunchtrain  “두레미담”  12:00 에 갈 사람!", "두레미담", time(12, 0)),
    ],
)
def test_a_complete_command_is_a_train(text, place, at):
    cmd = parse_command(text)
    assert (cmd.kind, cmd.place, cmd.at) == ("train", place, at)


@pytest.mark.parametrize(
    "text, place, at",
    [
        ("/lunchtrain", "", None),
        ("@_user_1 /lunchtrain", "", None),
        ("/lunchtrain 두레미담", "두레미담", None),
        ("/lunchtrain 두레미담에서", "두레미담", None),
        ("/lunchtrain 12:00", "", time(12, 0)),
        ("/lunchtrain 12시 반에", "", time(12, 30)),
    ],
)
def test_what_is_missing_is_asked_with_the_form_prefilled(text, place, at):
    cmd = parse_command(text)
    assert (cmd.kind, cmd.place, cmd.at) == ("form", place, at)


@pytest.mark.parametrize("text", ["/lunchtrain 두레미담 25:00", "/lunchtrain 두레미담 12:75", "/lunchtrain 두레미담 30시"])
def test_a_time_that_does_not_exist_is_an_error_with_an_example(text):
    cmd = parse_command(text)
    assert cmd.kind == "error" and "12:00" in cmd.error


@pytest.mark.parametrize("text, kind", [("/lunchtrain help", "help"), ("/lunchtrain 도움말", "help"), ("/lunchtrain 여기", "here"), ("/lunchtrain here", "here")])
def test_help_and_here(text, kind):
    assert parse_command(text).kind == kind


@pytest.mark.parametrize("text", ["", "안녕", "점심 먹을 사람?", "lunchtrain 두레미담 12:00", "두레미담 /lunchtrain 12:00"])
def test_anything_else_is_not_a_command(text):
    assert parse_command(text) is None


def test_a_long_place_is_cut():
    assert len(parse_command("/lunchtrain " + "가" * 80 + " 12:00").place) == 30
