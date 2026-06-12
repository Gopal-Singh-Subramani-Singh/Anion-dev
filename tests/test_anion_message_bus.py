"""tests/test_anion_message_bus.py — Coordinate: inter-agent pub/sub."""

from __future__ import annotations

from anion_message_bus import MessageBus


def test_publish_delivers_to_subscriber():
    bus = MessageBus()
    got = []
    bus.subscribe("aria.tool.done", lambda m: got.append(m.payload))
    bus.publish("aria.tool.done", {"tool": "open_url"})
    assert got == [{"tool": "open_url"}]


def test_wildcard_subscription():
    bus = MessageBus()
    got = []
    bus.subscribe("aria.*", lambda m: got.append(m.topic))
    bus.publish("aria.tool.done")
    bus.publish("aria.step.start")
    bus.publish("other.thing")  # must not match
    assert got == ["aria.tool.done", "aria.step.start"]


def test_replay_catches_up_late_subscriber():
    bus = MessageBus()
    bus.publish("m.a", 1)
    bus.publish("m.b", 2)
    seen = []
    bus.subscribe("m.*", lambda m: seen.append(m.payload), replay=True)
    assert seen == [1, 2]


def test_unsubscribe_stops_delivery():
    bus = MessageBus()
    got = []
    unsub = bus.subscribe("t", lambda m: got.append(m.seq))
    bus.publish("t")
    unsub()
    bus.publish("t")
    assert len(got) == 1


def test_bad_subscriber_does_not_break_others():
    bus = MessageBus()
    good = []
    bus.subscribe("t", lambda m: (_ for _ in ()).throw(RuntimeError("boom")))
    bus.subscribe("t", lambda m: good.append(m.seq))
    bus.publish("t")
    assert good == [1]


def test_history_returns_matching():
    bus = MessageBus(replay_size=10)
    bus.publish("a.x")
    bus.publish("b.y")
    bus.publish("a.z")
    topics = [m.topic for m in bus.history("a.*")]
    assert topics == ["a.x", "a.z"]


def test_replay_buffer_bounded():
    bus = MessageBus(replay_size=3)
    for i in range(5):
        bus.publish("t", i)
    payloads = [m.payload for m in bus.history("t")]
    assert payloads == [2, 3, 4]
