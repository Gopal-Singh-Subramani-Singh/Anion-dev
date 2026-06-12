"""test_aria_todos.py — Phase ARIA-ACTION todos engine tests."""

from __future__ import annotations


def test_add_and_list(aria_isolated):
    from assistant.todos import TodoEngine

    eng = TodoEngine()
    todo = eng.add("buy milk")
    assert todo["text"] == "buy milk"
    assert todo["status"] == "open"

    listed = eng.list({"status": "open"})
    assert any(t["id"] == todo["id"] for t in listed)


def test_add_links_to_active_thread(aria_isolated):
    from assistant.todos import TodoEngine

    eng = TodoEngine()
    todo = eng.add(
        "finish phase aria tests",
        context={"active_thread": "aria-action", "active_goal": "ship aria"},
    )
    assert todo["linked_thread"] == "aria-action"
    assert todo["linked_goal"] == "ship aria"


def test_add_links_to_dict_thread(aria_isolated):
    from assistant.todos import TodoEngine

    eng = TodoEngine()
    todo = eng.add(
        "wire scheduler",
        context={"active_thread": {"name": "live-assistant", "id": "t-1"}},
    )
    # Either name or id should be captured as linked_thread
    assert todo["linked_thread"] in {"live-assistant", "t-1"}


def test_complete_and_filter(aria_isolated):
    from assistant.todos import TodoEngine

    eng = TodoEngine()
    a = eng.add("write tests")
    b = eng.add("ship phase")
    eng.complete(a["id"])
    open_ = eng.list({"status": "open"})
    done = eng.list({"status": "done"})
    assert any(t["id"] == b["id"] for t in open_)
    assert any(t["id"] == a["id"] for t in done)


def test_delete(aria_isolated):
    from assistant.todos import TodoEngine

    eng = TodoEngine()
    todo = eng.add("delete me")
    res = eng.delete(todo["id"])
    assert res["deleted"] is True
    assert not any(t["id"] == todo["id"] for t in eng.list())


def test_parse_natural_intents(aria_isolated):
    from assistant.todos import parse_natural

    assert parse_natural("add todo buy milk")["action"] == "add"
    assert parse_natural("show todos")["action"] == "list"
    assert parse_natural("mark laundry done")["action"] == "complete"
    assert parse_natural("totally unrelated text")["action"] == "unknown"
