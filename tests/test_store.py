import pytest

from lunchtrain.store import CANCELLED, LAUNCHED, Store


def make(store, chat="oc_1", issuer="ou_a", place="두레미담", launch=1000, remind=700, now=100):
    return store.create_train(chat, issuer, place, launch, remind, now)


def test_a_new_train_has_its_issuer_aboard():
    store = Store(":memory:")
    train = make(store)
    assert train.passengers == ("ou_a",) and train.is_open and train.message_id is None and not train.reminded


def test_join_and_leave_say_whether_anything_changed():
    store = Store(":memory:")
    t = make(store)
    assert store.join(t.id, "ou_b", 110) is True
    assert store.join(t.id, "ou_b", 120) is False  # already aboard
    assert store.get(t.id).passengers == ("ou_a", "ou_b")  # in the order they came
    assert store.leave(t.id, "ou_b") is True
    assert store.leave(t.id, "ou_b") is False
    assert store.get(t.id).passengers == ("ou_a",)


def test_due_reminders_and_launches():
    store = Store(":memory:")
    t = make(store, launch=1000, remind=700)
    assert store.due_reminders(699) == [] and store.due_launches(999) == []
    assert [x.id for x in store.due_reminders(700)] == [t.id]
    assert [x.id for x in store.due_reminders(999)] == [t.id]
    assert store.due_reminders(1000) == []  # it left: no point in a reminder any more
    assert [x.id for x in store.due_launches(1000)] == [t.id]
    store.mark_reminded(t.id)
    assert store.due_reminders(800) == []
    store.set_status(t.id, LAUNCHED)
    assert store.due_launches(2000) == [] and store.open_trains() == []


def test_active_count_is_per_chat_and_only_open():
    store = Store(":memory:")
    a, b = make(store, chat="oc_1"), make(store, chat="oc_1")
    make(store, chat="oc_2")
    assert store.active_count("oc_1") == 2
    store.set_status(a.id, CANCELLED)
    assert store.active_count("oc_1") == 1 and store.active_count("oc_2") == 1


def test_purge_forgets_only_finished_old_trains_and_their_passengers():
    store = Store(":memory:")
    done, still_open = make(store, launch=100), make(store, launch=100)
    store.set_status(done.id, LAUNCHED)
    assert store.purge(500) == 1
    assert store.get(done.id) is None and store.get(still_open.id) is not None
    assert store._db.execute("SELECT COUNT(*) FROM passenger WHERE train_id = ?", (done.id,)).fetchone()[0] == 0


def test_the_menu_is_kept_with_the_train():
    store = Store(":memory:")
    assert make(store).menu == ""
    t = store.create_train("oc_1", "ou_a", "두레미담", 1000, 700, 100, "셀프코너 7,000\n뼈없는감자탕")
    assert store.get(t.id).menu == "셀프코너 7,000\n뼈없는감자탕"


def test_a_database_from_before_the_menu_gets_the_column(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.sqlite3")
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE train (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, message_id TEXT, issuer TEXT NOT NULL,
            place TEXT NOT NULL, launch_at INTEGER NOT NULL, remind_at INTEGER NOT NULL, reminded INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open', created_at INTEGER NOT NULL);
        CREATE TABLE passenger (train_id INTEGER NOT NULL, open_id TEXT NOT NULL, joined_at INTEGER NOT NULL, PRIMARY KEY (train_id, open_id));
        INSERT INTO train (chat_id, issuer, place, launch_at, remind_at, created_at) VALUES ('oc_1', 'ou_a', '두레미담', 1000, 700, 100);
        INSERT INTO passenger VALUES (1, 'ou_a', 100);
        """
    )
    old.commit()
    old.close()
    store = Store(path)  # opening it adds the column; the train from before is still there, without a menu
    assert store.get(1).menu == "" and store.get(1).passengers == ("ou_a",)
    assert store.create_train("oc_1", "ou_b", "301동식당", 2000, 1700, 200, "돌솥비빔밥 6,500").menu == "돌솥비빔밥 6,500"


def test_settings():
    store = Store(":memory:")
    assert store.get_setting("default_chat") == "" and store.get_setting("x", "d") == "d"
    store.set_setting("default_chat", "oc_1")
    store.set_setting("default_chat", "oc_2")
    assert store.get_setting("default_chat") == "oc_2"


def test_everything_survives_a_restart(tmp_path):
    path = str(tmp_path / "lunch.sqlite3")
    store = Store(path)
    t = make(store)
    store.set_message_id(t.id, "om_9")
    store.join(t.id, "ou_b", 120)
    store.set_setting("default_chat", "oc_1")
    store.close()

    again = Store(path)
    back = again.get(t.id)
    assert (back.message_id, back.passengers, back.place) == ("om_9", ("ou_a", "ou_b"), "두레미담")
    assert again.get_setting("default_chat") == "oc_1" and len(again.open_trains()) == 1
    # ids keep counting instead of starting over
    assert make(again).id == t.id + 1


def test_a_failed_transaction_changes_nothing():
    store = Store(":memory:")
    t = make(store)
    with pytest.raises(Exception):
        with store._tx() as db:
            db.execute("UPDATE train SET place = 'x' WHERE id = ?", (t.id,))
            raise RuntimeError("boom")
    assert store.get(t.id).place == "두레미담"
