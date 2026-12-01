"""The cards (Lark card JSON 2.0) and message texts.

- form_card: asks for the place and the time (submitted with one button).
- train_card: the shared card in the group chat; 탑승 / 하차 / 취소 edit it for everybody at once. After
  departure, or when it is cancelled, the same card turns grey and loses its buttons.
- notice_card: replaces the form once it has been used.

Passengers are written as <at id=…></at>, which Lark shows as the person's name, so the bot never needs
to look names up for the card.
"""

from __future__ import annotations

from datetime import datetime, time, tzinfo
from typing import Any

from .store import CANCELLED, LAUNCHED, Train

OTHER = "__other__"


def at_card(open_id: str) -> str:
    return f"<at id={open_id}></at>"


def at_text(open_id: str, name: str = "") -> str:
    return f'<at user_id="{open_id}">{name or "탑승자"}</at>'


def hhmm(epoch: int, tz: tzinfo) -> str:
    return datetime.fromtimestamp(epoch, tz).strftime("%H:%M")


def _text(content: str) -> dict[str, str]:
    return {"tag": "plain_text", "content": content}


def _markdown(content: str) -> dict[str, Any]:
    return {"tag": "markdown", "content": content}


def _card(title: str, template: str, elements: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": "2.0",
        "config": {"update_multi": True},
        "header": {"title": _text(title), "template": template},
        "body": {"elements": elements},
    }


def _button(label: str, value: dict[str, Any], kind: str = "default", **extra: Any) -> dict[str, Any]:
    return {
        "tag": "button",
        "text": _text(label),
        "type": kind,
        "width": "fill",
        "behaviors": [{"type": "callback", "value": value}],
        **extra,
    }


def _row(buttons: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "horizontal_spacing": "8px",
        "columns": [
            {"tag": "column", "width": "weighted", "weight": 1, "vertical_align": "top", "elements": [b]}
            for b in buttons
        ],
    }


# ---- the form ----

def default_time(now: datetime) -> str:
    """12:00 for the morning, 18:00 for the afternoon, otherwise the next half hour."""
    minutes = now.hour * 60 + now.minute
    if minutes < 11 * 60 + 50:
        return "12:00"
    if 14 * 60 <= minutes < 17 * 60 + 50:
        return "18:00"
    nxt = min((minutes // 30 + 1) * 30, 23 * 60 + 30)
    return f"{nxt // 60:02d}:{nxt % 60:02d}"


def form_card(owner: str, chat_kind: str, places: tuple[str, ...], place: str = "", at: time | None = None,
              now: datetime | None = None) -> dict[str, Any]:
    """chat_kind is "g" when the form was asked for in a group (the train goes there), else "p"."""
    in_list = place in places
    options = [{"text": _text(p), "value": p} for p in places]
    selector: dict[str, Any] = {
        "tag": "select_static",
        "name": "place",
        "width": "fill",
        "placeholder": _text("식당 고르기"),
        "options": options,
    }
    if in_list:
        selector["initial_option"] = place
    when = at.strftime("%H:%M") if at else default_time(now or datetime.now())
    form = {
        "tag": "form",
        "name": "train_form",
        "elements": [
            selector,
            {
                "tag": "input",
                "name": "place_other",
                "width": "fill",
                "placeholder": _text("목록에 없으면 직접 입력"),
                "default_value": "" if in_list else place,
            },
            {"tag": "picker_time", "name": "time", "width": "fill", "initial_time": when, "placeholder": _text("출발 시각")},
            _button(
                "기차 올리기", {"a": "create", "o": owner, "c": chat_kind}, "primary",
                name="submit", form_action_type="submit",
            ),
        ],
    }
    return _card(
        "🚂 점심 기차 만들기", "blue",
        [_markdown("식당과 출발 시각을 골라 주세요. 같이 갈 사람은 올라간 카드에서 **탑승**을 눌러요."), form],
    )


def notice_card(title: str, text: str, template: str = "green") -> dict[str, Any]:
    return _card(title, template, [_markdown(text)])


# ---- the train ----

def train_card(train: Train, tz: tzinfo) -> dict[str, Any]:
    when = hhmm(train.launch_at, tz)
    if train.status == LAUNCHED:
        title, template = f"🚂 {train.place} {when} 출발했어요", "grey"
    elif train.status == CANCELLED:
        title, template = f"🚫 {train.place} {when} 기차가 취소됐어요", "grey"
    else:
        title, template = f"🚂 {train.place} {when} 출발", "blue"
    riders = " ".join(at_card(o) for o in train.passengers) or "아직 없어요"
    elements: list[dict[str, Any]] = [
        _markdown(
            f"**🍚 장소**　{train.place}\n**🕐 출발**　오늘 {when}\n**🙋 만든 사람**　{at_card(train.issuer)}"
        ),
    ]
    if train.menu:
        # Plain text, not markdown: the menu has * and & in it (순살지코바닭구이*치즈떡사리).
        elements += [_markdown("**🍽 메뉴**"), {"tag": "div", "text": _text(train.menu)}]
    elements += [
        {"tag": "hr"},
        _markdown(f"**🚂 탑승자 {len(train.passengers)}명**\n{riders}"),
    ]
    if train.is_open:
        elements.append(
            _row([
                _button("탑승", {"a": "join", "t": train.id}, "primary"),
                _button("하차", {"a": "leave", "t": train.id}),
                _button("취소", {"a": "cancel", "t": train.id}, "danger"),
            ])
        )
    return _card(title, template, elements)


# ---- texts ----

def reminder_text(train: Train, tz: tzinfo, minutes: int, names: dict[str, str]) -> str:
    riders = " ".join(at_text(o, names.get(o, "")) for o in train.passengers)
    return f"🚂 {hhmm(train.launch_at, tz)} {train.place} 기차가 {minutes}분 뒤 출발해요! {riders}"


def launch_text(train: Train, tz: tzinfo, names: dict[str, str]) -> str:
    riders = " ".join(at_text(o, names.get(o, "")) for o in train.passengers)
    return f"🚂 출발합니다! {train.place} · 탑승자 {len(train.passengers)}명 {riders}"


def cancel_text(train: Train, tz: tzinfo, names: dict[str, str]) -> str:
    others = [o for o in train.passengers if o != train.issuer]
    riders = " ".join(at_text(o, names.get(o, "")) for o in others)
    return f"🚫 {hhmm(train.launch_at, tz)} {train.place} 기차가 취소됐어요. {riders}".rstrip()


HELP_TEXT = (
    "🚂 점심 기차 사용법\n"
    "• `/lunchtrain` — 입력 카드가 떠요. 식당과 시각을 고르면 그룹방에 기차가 올라가요.\n"
    "• `/lunchtrain 두레미담에서 12:00에` — 바로 올려요. (12시 반, 오후 6시처럼 써도 돼요)\n"
    "• 올라간 카드에서 **탑승** · **하차**를 누르면 다 같이 보는 카드가 바로 바뀌어요. **취소**는 만든 사람만 눌러요.\n"
    "• 출발 몇 분 전에 탑승자에게 알림이 가고, 출발 시각에 카드가 닫혀요.\n"
    "• 그룹방에서는 봇을 멘션해서 불러 주세요. 개인 메시지로 부르면 정해 둔 방에 올라가요. "
    "(방 정하기: 그 방에서 `/lunchtrain 여기`)"
)
