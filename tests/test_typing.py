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
    pause_s=1.0,
    look_s=0.3,
    fresh_s=0.5,
    hold_max_s=0.3,
    preview=False,
    preview_port=5557,
    preview_border_px=4,
)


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
    trig = TypingTrigger(CFG)
    trig.set_active(active)
    for i in range(15):  # 0.5 s of looking
        trig.gaze(100.0 + i / 30, target)
    return trig


def test_first_key_after_a_pause_moves_focus_then_typing_keeps_it() -> None:
    trig = trigger_looking_at("doc", active="editor")
    assert trig.on_key_press(100.5) == "doc"  # starts typing: focus goes where I look
    assert trig.on_key_press(100.6) is None  # the rest of the word stays there
    trig.gaze(100.7, "editor")  # glance back while typing...
    for i in range(10):
        trig.gaze(100.7 + i / 30, "editor")
    assert trig.on_key_press(101.2) is None  # ...still typing (0.6 s since the last key)
    assert trig.on_key_press(101.7) is None
    for i in range(12):
        trig.gaze(102.0 + i / 30, "editor")
    assert trig.on_key_press(102.8) == "editor"  # after a 1.1 s pause: a new start


def test_no_switch_when_already_there_or_gaze_is_unknown() -> None:
    assert trigger_looking_at("editor", active="editor").on_key_press(100.5) is None
    assert trigger_looking_at("doc", active="editor").on_key_press(103.0) is None  # gaze stale
    assert TypingTrigger(CFG).on_key_press(100.0) is None  # never saw a gaze


def test_hold_waits_for_the_switch_but_not_forever() -> None:
    switched = threading.Event()

    def quick(target) -> bool:
        time.sleep(0.02)
        switched.set()
        return True

    trig = trigger_looking_at("doc", active="editor")
    assert hold_and_switch(trig, 100.5, quick, hold_max_s=0.3) == "doc"
    assert switched.is_set()  # the key was held until focus had moved

    def stuck(target) -> bool:
        time.sleep(2.0)
        return True

    trig = trigger_looking_at("doc", active="editor")
    start = time.monotonic()
    assert hold_and_switch(trig, 100.5, stuck, hold_max_s=0.1) == "doc"
    assert time.monotonic() - start < 0.5  # the keyboard never waits longer than hold_max_s

    calls: list = []
    trig = trigger_looking_at("doc", active="editor")
    trig.on_key_press(100.5)
    assert hold_and_switch(trig, 100.6, calls.append, hold_max_s=0.3) is None
    assert calls == []  # in the middle of typing: passed through at once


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

    def start(self, on_press) -> None:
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
    typing = Typing(TypingTrigger(CFG), gate, backend)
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
        def start(self, on_press) -> None:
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
    trig.set_active("doc")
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
