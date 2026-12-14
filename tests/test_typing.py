"""Typing trigger: what counts as looking, when a key starts typing, holding the first key."""

import threading
import time

import pytest

from app.backends.base import KeyGate, KeyGateError, Rect, Screen, Window
from app.config import DecisionConfig, TargetConfig, TypingConfig
from app.decision import DwellDecider
from app.mapping import screen_target
from app.typing import LookTracker, TypingTrigger, hold_and_switch
from tests.test_window_mode import WINDOWS, FakeBackend, Script, look

CFG = TypingConfig(
    pause_s=0.5,
    late_look_s=1.0,
    look_s=0.3,
    fresh_s=0.5,
    settle_hold_s=0.3,
    hold_max_s=0.3,
    preview=False,
    preview_port=5557,
    preview_border_px=4,
)

SETTLE_S = 1.0


def test_look_needs_time_and_a_current_gaze() -> None:
    t = LookTracker(look_s=0.3, fresh_s=0.5)
    t.update(0.0, "a")
    assert t.stable(0.1) is None  # not looked at long enough
    t.update(0.2, None)  # a border: keeps the look
    t.update(0.35, "a")
    assert t.stable(0.4) == "a"
    assert t.stable(1.0) is None  # no gaze for 0.65 s: face lost
    t.update(1.0, "b")
    assert t.stable(1.1) is None  # moved on: b has to be looked at long enough itself


def trigger_looking_at(target: str, active: str) -> TypingTrigger:
    trig = TypingTrigger(CFG, SETTLE_S)
    trig.set_active(active, 100.0)
    for i in range(15):  # 0.5 s of looking
        trig.gaze(100.0 + i / 30, target)
    return trig


def test_first_key_after_a_pause_moves_focus_then_typing_keeps_it() -> None:
    trig = trigger_looking_at("doc", active="editor")
    assert trig.on_key_press(100.5) == "doc"  # starts typing: focus goes where I look
    assert trig.on_key_press(100.6) is None  # the rest of the word stays there
    for i in range(10):  # glance back while typing...
        trig.gaze(100.6 + i / 30, "editor")
    assert trig.on_key_press(101.0) is None  # ...still typing (0.4 s since the last key)
    assert trig.on_key_press(101.4) is None
    for i in range(12):
        trig.gaze(101.5 + i / 30, "editor")
    assert trig.on_key_press(102.0) == "editor"  # 0.6 s after the last key: a new start


def test_no_switch_when_already_there_or_gaze_is_unknown() -> None:
    assert trigger_looking_at("editor", active="editor").on_key_press(100.5) is None
    assert trigger_looking_at("doc", active="editor").on_key_press(103.0) is None  # gaze stale
    assert TypingTrigger(CFG, SETTLE_S).on_key_press(100.0) is None  # never saw a gaze


def test_hold_waits_for_the_switch_but_not_forever() -> None:
    switched = threading.Event()

    def quick(target) -> bool:
        time.sleep(0.02)
        switched.set()
        return True

    trig = trigger_looking_at("doc", active="editor")
    assert hold_and_switch(trig, 100.5, quick, settle_hold_s=0.3, hold_max_s=0.3) == "doc"
    assert switched.is_set()  # the key was held until focus had moved

    def stuck(target) -> bool:
        time.sleep(2.0)
        return True

    trig = trigger_looking_at("doc", active="editor")
    start = time.monotonic()
    assert hold_and_switch(trig, 100.5, stuck, settle_hold_s=0.3, hold_max_s=0.1) == "doc"
    assert time.monotonic() - start < 0.5  # the keyboard never waits longer than hold_max_s

    calls: list = []
    trig = trigger_looking_at("doc", active="editor")
    trig.on_key_press(100.5)
    assert hold_and_switch(trig, 100.6, calls.append, settle_hold_s=0.3, hold_max_s=0.3) is None
    assert calls == []  # in the middle of typing: passed through at once


def gaze_at(trig: TypingTrigger, target: str, start: float, seconds: float) -> None:
    """Gaze samples at 30 Hz from start until start + seconds."""
    for i in range(round(seconds * 30) + 1):
        trig.gaze(start + i / 30, target)


def test_burst_without_a_target_switches_once_when_the_gaze_settles() -> None:
    trig = TypingTrigger(CFG, SETTLE_S)
    trig.set_active("A", 100.0)
    trig.gaze(100.0, "B")
    assert trig.on_key_press(100.1) is None  # starts a burst, B not looked at long enough
    gaze_at(trig, "B", 100.0, 0.4)
    assert trig.on_key_press(100.4) == "B"  # same burst, the look is long enough now
    gaze_at(trig, "C", 100.45, 0.5)
    assert trig.on_key_press(100.8) is None  # at most one switch per burst


def test_burst_started_while_looking_at_the_active_window_never_moves() -> None:
    trig = trigger_looking_at("A", active="A")
    assert trig.on_key_press(100.5) is None
    gaze_at(trig, "B", 100.55, 0.4)
    assert trig.on_key_press(100.9) is None  # a glance at B mid-burst changes nothing
    gaze_at(trig, "B", 100.95, 0.3)
    assert trig.on_key_press(101.3) is None


def test_pending_burst_expires_after_late_look_s() -> None:
    trig = TypingTrigger(CFG, SETTLE_S)
    trig.set_active("A", 100.0)
    assert trig.on_key_press(100.0) is None
    assert trig.on_key_press(100.4) is None
    assert trig.on_key_press(100.8) is None
    gaze_at(trig, "B", 100.9, 0.3)  # stable at 101.2, but the burst began 1.2 s ago
    assert trig.on_key_press(101.2) is None
    assert trig.on_key_press(101.5) is None  # and the burst is over for good


def test_new_burst_after_a_pause_is_pending_again() -> None:
    trig = TypingTrigger(CFG, SETTLE_S)
    trig.set_active("A", 100.0)
    trig.on_key_press(100.0)
    trig.on_key_press(100.3)
    assert trig.on_key_press(100.8) is None  # 0.5 s later: a new burst, nothing looked at yet
    gaze_at(trig, "B", 100.8, 0.4)
    assert trig.on_key_press(101.3) == "B"  # 0.5 s later: one more new burst, B is stable


def test_autorepeat_keeps_a_burst_alive_and_never_switches() -> None:
    trig = TypingTrigger(CFG, SETTLE_S)
    trig.set_active("A", 100.0)
    assert trig.on_key_press(100.0) is None
    gaze_at(trig, "B", 100.0, 0.6)
    for t in (100.4, 100.8, 101.2, 101.6):  # a held key repeating
        trig.on_key_repeat(t)
    assert trig.on_key_press(101.9) is None  # 0.3 s after the last repeat: same burst
    assert trig.poll(101.9) == (None, False)
    # a repeat alone never starts a burst or switches
    trig2 = trigger_looking_at("B", active="A")
    trig2.on_key_repeat(100.5)
    assert trig2.poll(100.5) == (None, False)


class FakeTime:
    """A clock that only moves when sleep is called; gaze samples arrive from it."""

    def __init__(self, trig: TypingTrigger, start: float, target: str | None) -> None:
        self.trig, self.t, self.target = trig, start, target
        self.slept = 0.0

    def clock(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds
        self.slept += seconds
        if self.target:
            self.trig.gaze(self.t, self.target)


def settling_on_b() -> TypingTrigger:
    trig = TypingTrigger(CFG, SETTLE_S)
    trig.set_active("A", 100.0)
    trig.gaze(100.0, "B")
    trig.gaze(100.1, "B")  # B looked at for 0.1 s: not yet a target
    return trig


def test_hold_waits_for_the_gaze_to_settle() -> None:
    trig = settling_on_b()
    fake = FakeTime(trig, 100.1, "B")
    calls: list = []

    def switch(target) -> bool:
        calls.append(target)
        return True

    got = hold_and_switch(
        trig, 100.1, switch, settle_hold_s=0.3, hold_max_s=0.3, clock=fake.clock, sleep=fake.sleep
    )
    assert got == "B" and calls == ["B"]
    assert 0.15 <= fake.slept <= 0.3  # held until the look reached look_s, no longer


def test_hold_gives_up_when_the_gaze_goes_stale() -> None:
    trig = settling_on_b()
    fake = FakeTime(trig, 100.1, None)  # no more gaze samples
    calls: list = []
    got = hold_and_switch(
        trig,
        100.1,
        calls.append,
        settle_hold_s=0.3,
        hold_max_s=0.3,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    assert got is None and calls == []
    # stale after fresh_s (0.5 s) is longer than the settle budget: the budget ends it
    assert fake.slept == pytest.approx(0.3)


def test_hold_gives_up_when_the_look_keeps_changing() -> None:
    trig = TypingTrigger(CFG, SETTLE_S)
    trig.set_active("A", 100.0)
    trig.gaze(100.0, "B")

    class Wander(FakeTime):
        def sleep(self, seconds: float) -> None:
            self.target = "C" if self.target == "B" else "B"
            super().sleep(seconds)

    fake = Wander(trig, 100.0, "B")
    calls: list = []
    got = hold_and_switch(
        trig,
        100.0,
        calls.append,
        settle_hold_s=0.3,
        hold_max_s=0.3,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    assert got is None and calls == []
    assert fake.slept == pytest.approx(0.3)  # the sleep never overshoots the budget


def test_hold_stops_at_once_when_nothing_is_settling() -> None:
    trig = trigger_looking_at("A", active="A")  # looking at the focused window
    fake = FakeTime(trig, 100.5, "A")
    got = hold_and_switch(
        trig,
        100.5,
        lambda t: True,
        settle_hold_s=0.3,
        hold_max_s=0.3,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    assert got is None and fake.slept == 0.0


def test_late_target_still_gets_the_full_switch_wait() -> None:
    trig = TypingTrigger(CFG, SETTLE_S)
    trig.set_active("A", 100.0)
    trig.gaze(100.0, "B")
    trig.gaze(100.02, "B")
    fake = FakeTime(trig, 100.02, "B")
    done = threading.Event()

    def slow_switch(target) -> bool:
        time.sleep(0.1)
        done.set()
        return True

    # the look becomes long enough only at the very end of the settle budget (0.35 s)
    got = hold_and_switch(
        trig,
        100.0,
        slow_switch,
        settle_hold_s=0.35,
        hold_max_s=0.5,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    assert got == "B"
    assert done.is_set()  # the key waited for the switch: the switch had its own budget


def test_only_the_first_key_of_a_burst_is_held_but_later_keys_can_switch() -> None:
    trig = settling_on_b()
    assert trig.begin(100.1) == (None, True)  # starts the burst while B is settling
    gaze_at(trig, "B", 100.0, 0.2)
    trig.gaze(100.2, "C")
    trig.gaze(100.25, "C")  # the gaze moved on: C settling, and the burst is pending
    target, hold = trig.begin(100.3)
    assert (target, hold) == (None, False)  # a later key is never held
    gaze_at(trig, "C", 100.25, 0.3)
    assert trig.begin(100.7) == ("C", False)  # but it may still switch, once


def test_poll_decides_target_and_settling_together() -> None:
    trig = settling_on_b()
    assert trig.begin(100.1) == (None, True)
    assert trig.poll(100.15) == (None, True)
    trig.gaze(100.35, "B")  # the sample that makes the look long enough
    assert trig.poll(100.35) == ("B", False)  # the target is returned, never dropped
    assert trig.poll(100.31) == (None, False)


def test_switch_is_kept_until_the_window_list_confirms_or_settle_s_passes() -> None:
    trig = trigger_looking_at("B", active="A")
    assert trig.on_key_press(100.5) == "B"
    trig.set_active("A", 100.6)  # a stale list within settle_s
    assert trig.preview(100.6) is None  # B is taken as focused
    assert trig.on_key_press(101.2) is None  # a new burst looking at B does not re-switch
    trig.set_active("B", 100.7)  # the list catches up
    trig.set_active("A", 100.8)  # later the user really changes window
    assert trig.preview(100.8) == "B"

    trig = trigger_looking_at("B", active="A")
    assert trig.on_key_press(100.5) == "B"
    trig.set_active("A", 100.5 + SETTLE_S + 0.1)  # the list never confirmed: after settle_s
    assert trig.preview(100.5) == "B"


def test_screen_mode_target_keeps_a_manual_choice_on_that_screen() -> None:
    screens = [Screen(0, "A", Rect(0, 0, 100, 100))]
    top = Window("top", "t", Rect(0, 0, 100, 100), "A", 5, False)
    chosen = Window("chosen", "c", Rect(0, 0, 100, 100), "A", 2, True)
    assert screen_target(screens, [top, chosen], 0).id == "chosen"  # Alt+Tab there is kept
    assert screen_target(screens, [top], 0).id == "top"
    assert screen_target(screens, [], 0) is None


def test_bad_trigger_fails_at_load() -> None:
    with pytest.raises(ValueError, match="target.trigger"):
        TargetConfig(mode="window", dead_zone_px=100, refresh_s=0.5, settle_s=1.0, trigger="key")


class FakeGate(KeyGate):
    """Stops the loop after a few samples by reporting a failure, like a lost keyboard."""

    def __init__(self, fail_after: int) -> None:
        self.left = fail_after
        self.failed = None

    def start(self, on_press, on_repeat) -> None:
        pass

    def close(self) -> None:
        pass


def test_typing_loop_feeds_gaze_and_returns_when_the_gate_fails() -> None:
    from app.main import Typing, run_typing_mode

    class CountingScript(Script):
        def __init__(self, messages, gate) -> None:
            super().__init__(messages)
            self.gate = gate

        def recv(self, timeout: float):
            self.gate.left -= 1
            if self.gate.left == 0:
                self.gate.failed = "device unplugged"
            return super().recv(timeout)

    backend = FakeBackend(WINDOWS)
    gate = FakeGate(fail_after=40)
    typing = Typing(TypingTrigger(CFG, SETTLE_S), gate, backend)
    cfg = TargetConfig(
        mode="window", dead_zone_px=100, refresh_s=0.0, settle_s=1.0, trigger="typing"
    )
    messages = look(0.0, 3.0, 0, 1500, 500)  # looking at the right half
    run_typing_mode(
        backend,
        CountingScript(messages, gate),
        None,
        DwellDecider(DecisionConfig(0.4, 0.8, 0.6, 0.5)),
        cfg,
        typing,
    )
    assert backend.focused == []  # gaze alone never switches in typing mode
    assert typing.titles == {"right": "browser"}
    assert typing.trigger.on_key_press(messages[38].t + 0.01) == "right"  # a key would


def test_without_keyboard_access_the_app_falls_back_to_dwell(monkeypatch) -> None:
    import app.main as main
    from app.config import load_config

    class NoAccess(KeyGate):
        def start(self, on_press, on_repeat) -> None:
            raise KeyGateError("not allowed to read the keyboard")

        def close(self) -> None:
            pass

    closed: list = []

    class Backend(FakeBackend):
        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(main, "create_key_gate", NoAccess)
    monkeypatch.setattr(main, "create_backend", lambda: Backend(WINDOWS))
    assert main.start_typing(load_config()) is None
    assert closed == [True]  # the gate's own backend is not left open


def test_is_keyboard() -> None:
    from types import SimpleNamespace

    from app.backends.keys_evdev import VIRTUAL_NAME, is_keyboard

    ec = SimpleNamespace(
        EV_KEY=1, EV_REL=2, EV_ABS=3, KEY_A=30, KEY_Z=44, KEY_SPACE=57, BTN_LEFT=272, BTN_TOUCH=330
    )
    keyboard = {1: [30, 44, 57, 28]}
    assert is_keyboard(keyboard, "AT Translated Set 2 keyboard", ec)
    assert not is_keyboard({1: [272, 273]}, "mouse", ec)  # buttons only
    assert not is_keyboard(keyboard, VIRTUAL_NAME, ec)  # never our own virtual keyboard
    # a mouse that also claims letters (Logitech MX Master 3): never grabbed, it moves the pointer
    assert not is_keyboard({1: [30, 44, 57, 272], 2: [0, 1]}, "Logitech MX Master 3", ec)
    assert not is_keyboard({1: [30, 44, 57, 330], 3: [0, 1]}, "touchpad keyboard", ec)


def test_preview_shows_the_target_only_while_it_is_not_focused() -> None:
    trig = trigger_looking_at("doc", active="editor")
    assert trig.preview(100.5) == "doc"
    trig.set_active("doc", 100.0)
    assert trig.preview(100.5) is None  # already focused: no frame
    assert trigger_looking_at("doc", active="editor").preview(103.0) is None  # gaze stale


def test_preview_messages_and_sender(monkeypatch) -> None:
    import socket

    from app.backends.base import Rect
    from app.preview import PreviewSender, decode, encode

    r = Rect(10, 20, 300, 200)
    assert decode(encode(r)) == r and decode(encode(None)) is None
    for bad in (b"[1, 2, 3]", b'"x"', b"[0, 0, 0, 10]", b"[0, 0, true, 10]"):
        with pytest.raises(ValueError):
            decode(bad)

    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener.bind(("127.0.0.1", 0))
    listener.settimeout(1.0)
    sender = PreviewSender("127.0.0.1", listener.getsockname()[1])
    try:
        assert sender.update(r, now=0.0)
        assert not sender.update(r, now=0.5)  # unchanged: not sent again...
        assert sender.update(r, now=1.2)  # ...until RESEND_S has passed
        assert sender.update(None, now=1.3)  # a change goes out at once
        got = [decode(listener.recv(64)) for _ in range(3)]
        assert got == [r, r, None]
    finally:
        sender.close()
        assert decode(listener.recv(64)) is None  # closing clears the frame
        listener.close()
