"""Reads "/lunchtrain 두레미담에서 12:00에" and friends.

The words may come in either order, the time may be "12:00", "12시", "12시 반", "오후 6시 30분", and
"에서" / "에" after the words are ignored. Whatever is missing is asked for with a form card, so
"/lunchtrain" alone, or with only a place or only a time, opens the form (prefilled with what was given).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import time

COMMANDS = ("/lunchtrain", "/점심기차", "/기차")
HELP_WORDS = {"help", "도움", "도움말", "사용법", "?"}
HERE_WORDS = {"여기", "here", "setchat"}

MEAL_WORDS = ("오전", "오후", "아침", "점심", "저녁")
# Words that carry no place: particles left behind once the time is cut out, and chatter.
FILLERS = {
    "에", "에서", "으로", "로",
    "가자", "갑시다", "갈", "사람", "갈사람", "같이", "먹자", "먹으러", "밥", "기차", "출발",
}

_MENTION = re.compile(r"@_user_\d+")
_MEAL = re.compile("|".join(MEAL_WORDS))
_TIME_COLON = re.compile(r"(?P<h>\d{1,2})\s*:\s*(?P<m>\d{2})")
_TIME_SI = re.compile(r"(?P<h>\d{1,2})\s*시(?:\s*(?:(?P<half>반)|(?P<m>\d{1,2})\s*분))?")

TIME_HELP = "예: 12:00, 12시 반, 오후 6시"


@dataclass(frozen=True)
class Command:
    """kind: help | here | train (place and time given) | form (ask for the rest) | error."""

    kind: str
    place: str = ""
    at: time | None = None
    error: str = ""


def strip_mentions(text: str) -> str:
    """Lark writes a mention in a group message as @_user_1."""
    return _MENTION.sub(" ", text or "")


def _hour(hour: int, hint: str | None) -> int:
    if hint in ("오후", "저녁") and 1 <= hour <= 11:
        return hour + 12
    if hint == "점심" and 1 <= hour <= 6:
        return hour + 12
    if hint == "오전" and hour == 12:
        return 0
    if hint is None and 1 <= hour <= 6:
        return hour + 12  # nobody has lunch at 1 a.m.
    return hour


def clean_place(text: str) -> str:
    out = []
    for tok in text.replace("　", " ").split():
        tok = tok.strip("\"'“”‘’`.,!?~")
        if not tok or tok in FILLERS:
            continue
        for particle in ("에서", "으로", "에"):
            if tok.endswith(particle) and len(tok) > len(particle) + 1:
                tok = tok[: -len(particle)]
                break
        out.append(tok)
    return " ".join(out)[:30]


def parse_time_text(text: str) -> tuple[time | None, str, str]:
    """(time, text without it, error). time is None and error empty when there is no time in it."""
    hint_match = _MEAL.search(text)
    hint = hint_match.group(0) if hint_match else None
    text = _MEAL.sub(" ", text)
    match = _TIME_COLON.search(text) or _TIME_SI.search(text)
    if not match:
        return None, text, ""
    hour = int(match.group("h"))
    minute = 30 if match.groupdict().get("half") else int(match.group("m") or 0)
    rest = text[: match.start()] + " " + text[match.end():]
    if hour > 23 or minute > 59:
        return None, rest, f"시각이 올바르지 않아요 ({match.group(0).strip()}). {TIME_HELP}"
    return time(_hour(hour, hint), minute), rest, ""


def parse_command(text: str) -> Command | None:
    """None when the text is not a lunchtrain command at all."""
    clean = strip_mentions(text).strip()
    head, _, rest = clean.partition(" ")
    if head.lower() not in COMMANDS:
        return None
    rest = rest.strip()
    if rest.lower() in HELP_WORDS:
        return Command("help")
    if rest.lower() in HERE_WORDS:
        return Command("here")
    at, remainder, error = parse_time_text(rest)
    if error:
        return Command("error", error=error)
    place = clean_place(remainder)
    if place and at:
        return Command("train", place=place, at=at)
    return Command("form", place=place, at=at)
