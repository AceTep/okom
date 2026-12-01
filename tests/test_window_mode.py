"""Window mode: the window under the gaze point, dead zones, and the whole loop with fakes."""

import pytest

from app.backends.base import FocusBackend, Rect, Screen, Window
from app.config import DecisionConfig, TargetConfig
from app.decision import DwellDecider
from app.mapping import window_under_gaze
from shared.protocol import GazeMessage

SCREENS = [
    Screen(0, "HDMI-A-1", Rect(0, 0, 1920, 1080)),
    Screen(1, "eDP-1", Rect(0, 1080, 1920, 1080)),
]
# monitor split into two halves, laptop with a big window and a small one on top of it
LEFT = Window("left", "editor", Rect(0, 0, 960, 1080), "HDMI-A-1", 4, True)
RIGHT = Window("right", "browser", Rect(960, 0, 960, 1080), "HDMI-A-1", 3, False)
BIG = Window("big", "terminal", Rect(0, 1080, 1920, 1080), "eDP-1", 1, False)
SMALL = Window("small", "chat", Rect(1200, 1380, 500, 400), "eDP-1", 2, False)
WINDOWS = [LEFT, RIGHT, BIG, SMALL]
DEAD = 100


def under(screen: int, x_px: float, y_px: float, windows=WINDOWS) -> str | None:
    """Window id under a point given in pixels within the screen."""
    r = SCREENS[screen].rect
    w = window_under_gaze(SCREENS, windows, screen, x_px / r.w, y_px / r.h, DEAD)
    return None if w is None else w.id


def test_side_by_side_windows_with_dead_zone_on_the_shared_edge() -> None:
    assert under(0, 400, 500) == "left"
    assert under(0, 1500, 500) == "right"
    assert under(0, 900, 500) is None  # 60 px from the border: could be either
    assert under(0, 1010, 500) is None
    assert under(0, 850, 500) == "left"  # just outside the dead zone


def test_screen_edges_are_not_dead() -> None:
    assert under(0, 10, 10) == "left"  # probes leave the screen: nothing to confuse
    assert under(0, 1910, 1070) == "right"


def test_window_on_top_wins_and_its_edges_are_dead_from_both_sides() -> None:
    assert under(1, 1450, 300 + 200) == "small"  # inside the small window on top
    assert under(1, 300, 500) == "big"
    assert under(1, 1150, 500) is None  # 50 px left of the small window
    assert under(1, 1250, 500) is None  # 50 px inside it


def test_empty_desktop_and_unknown_screen() -> None:
    assert under(0, 400, 500, windows=[RIGHT]) is None  # nothing there
    assert window_under_gaze(SCREENS, WINDOWS, 5, 0.5, 0.5, DEAD) is None


def test_border_crossing_does_not_restart_the_dwell() -> None:
    d = DwellDecider(DecisionConfig(dwell_s=0.4, cooldown_s=0.8, min_conf=0.6, max_gap_s=0.5))
    d.current = "left"
    frames = [(i / 30, "right") for i in range(6)]  # 0.2 s on "right"
    frames += [(i / 30, None) for i in range(6, 9)]  # 0.1 s on the border
    frames += [(i / 30, "right") for i in range(9, 30)]
    switched = next(t for t, target in frames if d.feed(t, target) is not None)
    # 0.4 s on "right" in total: the time before the border counts (no restart, which
    # would switch at ~0.7 s), the time on it does not (it would switch at ~0.4 s)
    assert 0.49 < switched < 0.56


def test_bad_mode_fails_at_load() -> None:
    with pytest.raises(ValueError, match="target.mode"):
        TargetConfig(mode="windows", dead_zone_px=100, refresh_s=0.5, settle_s=1.0)


class FakeBackend(FocusBackend):
    name = "fake"

    def __init__(self, windows: list[Window]) -> None:
        self.windows = list(windows)
        self.focused: list[str] = []
        self.snapshots = 0

    def list_screens(self) -> list[Screen]:
        return SCREENS

    def list_windows(self) -> list[Window]:
        self.snapshots += 1
        return self.windows

    def focus(self, window_id: str) -> bool:
        self.focused.append(window_id)
        self.windows = [
            Window(w.id, w.title, w.rect, w.screen, w.stack, w.id == window_id)
            for w in self.windows
        ]
        return True


class Script:
    """Receiver that plays a list of messages, then stops the loop."""

    def __init__(self, messages: list[GazeMessage]) -> None:
        self.messages = list(messages)

    def recv(self, timeout: float):
        if not self.messages:
            raise KeyboardInterrupt
        return self.messages.pop(0)


def gaze(t: float, screen: int, x_px: float, y_px: float) -> GazeMessage:
    r = SCREENS[screen].rect
    return GazeMessage(
        t=t, face=True, users=1, screen=screen, x=x_px / r.w, y=y_px / r.h, conf=0.9, blink=False
    )


def look(start: float, seconds: float, screen: int, x_px: float, y_px: float) -> list:
    return [gaze(start + i / 30, screen, x_px, y_px) for i in range(round(seconds * 30))]


def test_window_mode_loop_focuses_the_window_looked_at() -> None:
    from app.main import run_window_mode

    backend = FakeBackend(WINDOWS)
    messages = (
        look(0.0, 0.3, 0, 1500, 500)  # glance at the right half: too short
        + look(0.3, 1.0, 0, 400, 500)  # back to the left one, which has focus
        + look(1.3, 1.0, 0, 960, 500)  # on the border between them: dead zone
        + look(2.3, 0.6, 0, 1500, 500)  # settle on the right half
        + look(2.9, 1.0, 1, 1450, 500)  # then the small window on the laptop
    )
    decider = DwellDecider(DecisionConfig(0.4, 0.8, 0.6, 0.5), current="left")
    cfg = TargetConfig(mode="window", dead_zone_px=DEAD, refresh_s=0.0, settle_s=1.0)
    with pytest.raises(KeyboardInterrupt):
        run_window_mode(backend, Script(messages), None, decider, cfg)
    assert backend.focused == ["right", "small"]


def test_far_edge_of_the_screen_still_has_a_window() -> None:
    # gaze.main clips a look past the edge to exactly 1.0
    assert window_under_gaze(SCREENS, WINDOWS, 0, 1.0, 0.5, DEAD).id == "right"
    assert window_under_gaze(SCREENS, WINDOWS, 1, 0.2, 1.0, DEAD).id == "big"


class LaggingBackend(FakeBackend):
    """Like KWin: a focus change shows up in the window list only a few reads later."""

    def __init__(self, windows: list[Window], lag_reads: int) -> None:
        super().__init__(windows)
        self.lag_reads = lag_reads
        self._pending: tuple[str, int] | None = None

    def list_windows(self) -> list[Window]:
        if self._pending is not None:
            wid, left = self._pending
            if left == 0:
                super().focus(wid)
                self.focused.pop()  # applying it is not a new request
                self._pending = None
            else:
                self._pending = (wid, left - 1)
        return super().list_windows()

    def focus(self, window_id: str) -> bool:
        self.focused.append(window_id)
        self._pending = (window_id, self.lag_reads)
        return True


def test_late_focus_report_does_not_cause_a_second_switch() -> None:
    from app.main import run_window_mode

    backend = LaggingBackend(WINDOWS, lag_reads=27)  # 0.9 s: longer than the cooldown
    decider = DwellDecider(DecisionConfig(0.4, 0.8, 0.6, 0.5), current="left")
    cfg = TargetConfig(mode="window", dead_zone_px=DEAD, refresh_s=0.0, settle_s=1.0)
    with pytest.raises(KeyboardInterrupt):
        run_window_mode(backend, Script(look(0.0, 3.0, 0, 1500, 500)), None, decider, cfg)
    assert backend.focused == ["right"]  # once, although the list showed "left" for a while


def test_dead_zone_sees_diagonal_corners_and_narrow_windows() -> None:
    big = Window("big", "big", Rect(0, 0, 1920, 1080), "HDMI-A-1", 1, False)
    corner = Window("corner", "c", Rect(560, 560, 400, 300), "HDMI-A-1", 2, False)
    narrow = Window("narrow", "n", Rect(1530, 100, 60, 800), "HDMI-A-1", 2, False)
    windows = [big, corner, narrow]
    assert under(0, 500, 500, windows) is None  # corner ~85 px away on the diagonal
    assert under(0, 1500, 500, windows) is None  # 60 px wide window between the far probes
    assert under(0, 300, 300, windows) == "big"


def test_time_on_a_border_does_not_count_towards_the_dwell() -> None:
    d = DwellDecider(DecisionConfig(dwell_s=0.4, cooldown_s=0.8, min_conf=0.6, max_gap_s=0.5))
    d.current = "left"
    assert d.feed(0.0, "right") is None
    for i in range(1, 15):  # 0.03 .. 0.45 s in the dead zone
        assert d.feed(i / 30, None) is None
    assert d.feed(0.46, "right") is None  # only ~2 frames on "right" so far
    t = 0.46
    while (chosen := d.feed(t, "right")) is None:
        t += 1 / 30
    assert chosen == "right" and t > 0.8  # a full 0.4 s on "right" itself


def test_failing_backend_is_logged_once_not_per_sample(caplog) -> None:
    from app.main import run_window_mode

    class Broken(FakeBackend):
        def list_windows(self) -> list[Window]:
            self.snapshots += 1
            raise RuntimeError("KWin does not answer")

    backend = Broken(WINDOWS)
    decider = DwellDecider(DecisionConfig(0.4, 0.8, 0.6, 0.5), current="left")
    cfg = TargetConfig(mode="window", dead_zone_px=DEAD, refresh_s=0.0, settle_s=1.0)
    with pytest.raises(KeyboardInterrupt):
        run_window_mode(backend, Script(look(0.0, 2.0, 0, 1500, 500)), None, decider, cfg)
    failures = [r for r in caplog.records if "window list failed" in r.getMessage()]
    assert len(failures) == 1 and backend.focused == []
