import itertools
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from lunchtrain.config import Config
from lunchtrain.service import Bot, Incoming
from lunchtrain.store import Store

TZ = ZoneInfo("Asia/Seoul")
GROUP = "oc_group"
DM = "oc_dm_kim"
KIM, LEE, PARK = "ou_kim", "ou_lee", "ou_park"


class FakeLark:
    """Records what the bot sends instead of calling Lark."""

    def __init__(self):
        self.calls = []
        self.names = {KIM: "Kim", LEE: "Lee", PARK: "Park"}
        self.fail_send = False
        self.fail_reply_for = set()
        self._ids = itertools.count(1)

    def _record(self, kind, target, payload):
        self.calls.append((kind, target, payload))
        return f"om_{next(self._ids)}"

    def send_card(self, chat_id, card):
        if self.fail_send:
            raise RuntimeError("lark is down")
        return self._record("send_card", chat_id, card)

    def reply_card(self, message_id, card):
        return self._record("reply_card", message_id, card)

    def reply_text(self, message_id, text):
        if message_id in self.fail_reply_for:
            raise RuntimeError("reply failed")
        return self._record("reply_text", message_id, text)

    def update_card(self, message_id, card):
        self.calls.append(("update_card", message_id, card))

    def user_name(self, open_id):
        return self.names.get(open_id, "")

    def open_id_by_union(self, union_id):
        if union_id == "boom":
            raise RuntimeError("lark is down")
        return {"on_kim": KIM, "on_lee": LEE}.get(union_id)

    def of(self, kind):
        return [c for c in self.calls if c[0] == kind]


class Clock:
    def __init__(self, at):
        self.t = at.timestamp()

    def __call__(self):
        return self.t

    def advance(self, minutes):
        self.t += minutes * 60


def make_cfg(**over):
    base = dict(app_id="app", app_secret="secret", db_path=":memory:", heartbeat_path="/tmp/lunchtrain-test.heartbeat")
    base.update(over)
    return Config(**base)


@pytest.fixture
def env():
    lark = FakeLark()
    clock = Clock(datetime(2026, 12, 1, 11, 0, tzinfo=TZ))  # a Tuesday, 11:00 in Seoul
    store = Store(":memory:")
    cfg = make_cfg()
    bot = Bot(cfg, store, lark, clock=clock, run_later=lambda fn: fn())
    return SimpleNamespace(bot=bot, lark=lark, clock=clock, store=store, cfg=cfg)


def say(env, text, sender=KIM, chat=GROUP, kind="group", mid=None):
    mid = mid or f"in_{len(env.lark.calls)}_{text[:6]}"
    env.bot.on_message(Incoming(mid, chat, kind, sender, text))
    return mid
