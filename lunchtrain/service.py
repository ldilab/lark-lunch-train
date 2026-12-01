"""What the bot does: reads commands, issues trains, handles the card buttons, and runs the reminders.

Nothing here knows the Lark SDK. Messages come in as `Incoming`, button presses as `CardClick`, and
the Lark calls go through the small `Lark` interface (lunchtrain/larkapi.py has the real one), which
is what the tests replace.
"""

from __future__ import annotations

import logging
import re
import threading
import time as _time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path
from typing import Protocol

from . import cards
from .config import Config
from .parse import parse_command
from .store import CANCELLED, LAUNCHED, Store, Train

log = logging.getLogger("lunchtrain")

# A train that left while the bot was down is closed quietly if it is later than this.
LATE_SECONDS = 15 * 60


class Lark(Protocol):
    def send_card(self, chat_id: str, card: dict) -> str: ...
    def reply_card(self, message_id: str, card: dict) -> str: ...
    def reply_text(self, message_id: str, text: str) -> str: ...
    def update_card(self, message_id: str, card: dict) -> None: ...
    def user_name(self, open_id: str) -> str: ...
    def open_id_by_union(self, union_id: str) -> str | None: ...


@dataclass(frozen=True)
class Incoming:
    message_id: str
    chat_id: str
    chat_type: str  # "p2p" or a group kind
    sender: str
    text: str


@dataclass(frozen=True)
class CardClick:
    operator: str
    message_id: str
    chat_id: str
    value: dict = field(default_factory=dict)
    form: dict = field(default_factory=dict)


@dataclass(frozen=True)
class CardReply:
    kind: str  # toast kind: info | success | warning | error
    toast: str
    card: dict | None = None


class IssueError(Exception):
    """A train that cannot be posted. kind: time | busy | lark; the message is for the person."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


# The HTTP status the API answers with for each kind of IssueError.
ISSUE_STATUS = {"time": 400, "busy": 409, "lark": 502}


def _run_in_thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True).start()


_HHMM = re.compile(r"(\d{1,2})\s*:\s*(\d{2})")


class Bot:
    def __init__(self, cfg: Config, store: Store, lark: Lark, clock: Callable[[], float] = _time.time,
                 run_later: Callable[[Callable[[], None]], None] = _run_in_thread) -> None:
        self.cfg = cfg
        self.store = store
        self.lark = lark
        self.clock = clock
        self._run_later = run_later
        self._lock = threading.RLock()
        self._names: dict[str, str] = {}
        self._seen: OrderedDict[str, None] = OrderedDict()

    # ---- helpers ----

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.clock(), self.cfg.tz)

    def _duplicate(self, message_id: str) -> bool:
        """Lark may deliver an event twice."""
        with self._lock:
            if message_id in self._seen:
                return True
            self._seen[message_id] = None
            while len(self._seen) > 500:
                self._seen.popitem(last=False)
        return False

    def default_chat(self) -> str:
        return self.store.get_setting("default_chat") or self.cfg.default_chat_id

    def _names_for(self, open_ids: tuple[str, ...] | list[str]) -> dict[str, str]:
        out = {}
        for oid in open_ids:
            if oid not in self._names:
                try:
                    name = self.lark.user_name(oid)
                except Exception:  # noqa: BLE001 - a name is nice to have, not needed
                    log.warning("could not look up the name of %s", oid)
                    name = ""
                if name:
                    self._names[oid] = name
            out[oid] = self._names.get(oid, "")
        return out

    # ---- messages ----

    def on_message(self, msg: Incoming) -> None:
        if self._duplicate(msg.message_id):
            return
        cmd = parse_command(msg.text)
        group = msg.chat_type != "p2p"
        if cmd is None or cmd.kind == "help":
            self.lark.reply_text(msg.message_id, cards.HELP_TEXT)
        elif cmd.kind == "error":
            self.lark.reply_text(msg.message_id, cmd.error)
        elif cmd.kind == "here":
            self._set_default_chat(msg, group)
        elif cmd.kind == "form":
            card = cards.form_card(msg.sender, "g" if group else "p", self.cfg.places, cmd.place, cmd.at, self.now())
            self.lark.reply_card(msg.message_id, card)
        else:
            assert cmd.at is not None
            train, error = self._issue(msg.chat_id, group, msg.sender, cmd.place, cmd.at)
            if error:
                self.lark.reply_text(msg.message_id, error)
            elif train and train.chat_id != msg.chat_id:
                self.lark.reply_text(msg.message_id, f"🚂 {cmd.place} {cmd.at:%H:%M} 기차를 그룹방에 올렸어요.")

    def _set_default_chat(self, msg: Incoming, group: bool) -> None:
        if not group:
            self.lark.reply_text(msg.message_id, "그룹방에서 봇을 멘션해서 보내 주세요. 그 방이 기차가 올라갈 방이 돼요.")
        elif self.cfg.admin_open_ids and msg.sender not in self.cfg.admin_open_ids:
            self.lark.reply_text(msg.message_id, "기차 방은 관리자만 정할 수 있어요.")
        else:
            self.store.set_setting("default_chat", msg.chat_id)
            self.lark.reply_text(msg.message_id, "이 방을 기차가 올라가는 방으로 정했어요. 개인 메시지로 부른 기차도 여기에 올라가요.")

    def _issue(self, origin_chat: str, group: bool, issuer: str, place: str, at: time) -> tuple[Train | None, str]:
        """Creates a train and posts its card. (train, "") or (None, what to tell the person)."""
        chat = origin_chat if group else self.default_chat()
        if not chat:
            return None, "기차를 올릴 그룹방이 아직 없어요. 그룹방에서 봇을 멘션해 `/lunchtrain 여기`를 먼저 보내 주세요."
        try:
            return self._post_train(chat, issuer, place, at), ""
        except IssueError as exc:
            return None, exc.message

    def _post_train(self, chat: str, issuer: str, place: str, at: time, menu: str = "") -> Train:
        """Creates the train with its issuer aboard and posts the card in `chat`. Raises IssueError."""
        now = self.now()
        launch = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
        if launch.timestamp() <= now.timestamp() + 60:
            raise IssueError("time", f"이미 지난 시각이에요 ({at:%H:%M}). 지금은 {now:%H:%M}이에요.")
        with self._lock:
            active = self.store.active_count(chat)
            if active >= self.cfg.max_active:
                raise IssueError("busy", f"이 방에는 기차가 이미 {active}대 떠 있어요. 끝나거나 취소된 뒤에 올려 주세요.")
            launch_ts = int(launch.timestamp())
            remind_ts = launch_ts - self.cfg.remind_minutes * 60
            train = self.store.create_train(chat, issuer, place, launch_ts, remind_ts, int(now.timestamp()), menu)
            if remind_ts <= int(now.timestamp()):
                self.store.mark_reminded(train.id)  # it leaves too soon for a reminder
        try:
            message_id = self.lark.send_card(chat, cards.train_card(train, self.cfg.tz))
        except Exception:  # noqa: BLE001
            log.exception("could not post the card of train %s", train.id)
            self.store.set_status(train.id, CANCELLED)
            raise IssueError("lark", "카드를 올리지 못했어요. 잠시 뒤에 다시 해 주세요.") from None
        self.store.set_message_id(train.id, message_id)
        log.info("train %s: %s %s in %s by %s", train.id, place, f"{at:%H:%M}", chat, issuer)
        posted = self.store.get(train.id)
        assert posted is not None
        return posted

    # ---- the internal API (the dashboard) ----

    def issue_for(self, chat_id: str, place: str, at: time, union_id: str, menu: str = "") -> tuple[int, dict]:
        """Posts a train on behalf of a person known by their union_id, with the menu to show on the card
        if there is one. (HTTP status, JSON body)."""
        allowed = self.cfg.api_chats or ((self.default_chat(),) if self.default_chat() else ())
        if not allowed:
            return 503, {"error": "기차를 올릴 방이 정해지지 않았어요."}
        chat = chat_id or allowed[0]
        if chat not in allowed:
            log.warning("api: refused a train for a chat that is not allowed")
            return 403, {"error": "그 방에는 기차를 올릴 수 없어요."}
        if not union_id:
            return 400, {"error": "만든 사람의 Lark 계정(union_id)이 필요해요."}
        try:
            issuer = self.lark.open_id_by_union(union_id)
        except Exception:  # noqa: BLE001
            log.exception("api: could not look up the person")
            return 502, {"error": "Lark에서 사람을 찾지 못했어요. 잠시 뒤에 다시 해 주세요."}
        if not issuer:
            return 404, {"error": "Lark에서 이 계정을 찾을 수 없어요."}
        try:
            train = self._post_train(chat, issuer, place, at, menu)
        except IssueError as exc:
            return ISSUE_STATUS[exc.kind], {"error": exc.message}
        return 201, {
            "id": train.id, "chat": chat, "messageId": train.message_id, "place": train.place,
            "at": f"{at:%H:%M}", "launchAt": train.launch_at,
        }

    # ---- card buttons ----

    def on_card(self, click: CardClick) -> CardReply:
        action = click.value.get("a")
        if action == "create":
            return self._create_from_form(click)
        if action in ("join", "leave", "cancel"):
            return self._ride(click, action)
        return CardReply("info", "알 수 없는 버튼이에요.")

    def _create_from_form(self, click: CardClick) -> CardReply:
        if click.operator != click.value.get("o"):
            return CardReply("warning", "이 카드를 연 사람만 쓸 수 있어요.")
        form = click.form
        place = (str(form.get("place_other") or "").strip() or str(form.get("place") or "").strip())[:30]
        if not place:
            return CardReply("warning", "식당을 고르거나 직접 적어 주세요.")
        match = _HHMM.search(str(form.get("time") or ""))
        if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
            return CardReply("warning", "출발 시각을 골라 주세요.")
        at = time(int(match.group(1)), int(match.group(2)))
        train, error = self._issue(click.chat_id, click.value.get("c") == "g", click.operator, place, at)
        if error:
            return CardReply("warning", error)
        assert train is not None
        done = cards.notice_card("🚂 기차를 올렸어요", f"**{place}** · {at:%H:%M} 출발\n올라간 카드에서 **탑승**을 눌러 주세요.")
        return CardReply("success", "기차를 올렸어요", done)

    def _ride(self, click: CardClick, action: str) -> CardReply:
        try:
            train_id = int(click.value.get("t", 0))
        except (TypeError, ValueError):
            return CardReply("info", "알 수 없는 버튼이에요.")
        who = click.operator
        with self._lock:
            train = self.store.get(train_id)
            if train is None:
                return CardReply("info", "없는 기차예요.")
            if not train.is_open:
                return CardReply("info", "이미 출발했거나 취소된 기차예요.", cards.train_card(train, self.cfg.tz))
            if action == "join":
                joined = self.store.join(train_id, who, int(self.clock()))
                kind, text = ("success", "탑승했어요 🚂") if joined else ("info", "이미 타고 있어요.")
            elif action == "leave":
                if who == train.issuer:
                    return CardReply("warning", "만든 사람은 하차 대신 취소를 눌러 주세요.")
                left = self.store.leave(train_id, who)
                kind, text = ("success", "하차했어요.") if left else ("info", "타고 있지 않아요.")
            else:
                if who != train.issuer:
                    return CardReply("warning", "만든 사람만 취소할 수 있어요.")
                self.store.set_status(train_id, CANCELLED)
                kind, text = "success", "기차를 취소했어요."
            train = self.store.get(train_id)
        assert train is not None
        if action == "cancel":
            self._run_later(lambda: self._guard(self._notify_cancel, train))
        return CardReply(kind, text, cards.train_card(train, self.cfg.tz))

    # ---- the clock ----

    def tick(self) -> None:
        """Reminds the trains whose time came and closes the ones that left."""
        now = int(self.clock())
        for train in self.store.due_reminders(now):
            self.store.mark_reminded(train.id)  # at most once, even if the message fails
            self._guard(self._remind, train, now)
        for train in self.store.due_launches(now):
            self.store.set_status(train.id, LAUNCHED)
            fresh = self.store.get(train.id)
            if fresh is not None:
                self._guard(self._launch, fresh, now)

    def _guard(self, fn: Callable, *args) -> None:
        try:
            fn(*args)
        except Exception:  # noqa: BLE001 - one failed message must not stop the others
            log.exception("%s failed", getattr(fn, "__name__", fn))

    def _remind(self, train: Train, now: int) -> None:
        if not train.message_id:
            return
        minutes = max(1, (train.launch_at - now + 59) // 60)
        names = self._names_for(train.passengers)
        self.lark.reply_text(train.message_id, cards.reminder_text(train, self.cfg.tz, minutes, names))

    def _launch(self, train: Train, now: int) -> None:
        if not train.message_id:
            return
        self.lark.update_card(train.message_id, cards.train_card(train, self.cfg.tz))
        if now - train.launch_at <= LATE_SECONDS:
            names = self._names_for(train.passengers)
            self.lark.reply_text(train.message_id, cards.launch_text(train, self.cfg.tz, names))

    def _notify_cancel(self, train: Train) -> None:
        if train.message_id and len(train.passengers) > 1:
            names = self._names_for([o for o in train.passengers if o != train.issuer])
            self.lark.reply_text(train.message_id, cards.cancel_text(train, self.cfg.tz, names))

    def run_scheduler(self, stop: threading.Event, interval: float = 15.0) -> None:
        """Runs tick() every `interval` seconds and touches the heartbeat file the container checks."""
        beat = Path(self.cfg.heartbeat_path)
        while not stop.is_set():
            self._guard(self.tick)
            try:
                beat.touch()
            except OSError:
                pass
            stop.wait(interval)
