"""The gaze dot's logic without a window: which dot to draw, and the CSV log."""

import csv

import pytest

from gaze.monitor import CsvLog, Dot, DotState
from shared.protocol import GazeMessage


def msg(screen=0, x=0.3, y=0.6, face=True, conf=0.9) -> GazeMessage:
    users = 1 if face else 0
    return GazeMessage(
        t=1.0, face=face, users=users, screen=screen, x=x, y=y, conf=conf, blink=False
    )


def test_dot_follows_confident_messages() -> None:
    s = DotState(stale_s=0.5)
    assert s.current(0.0) is None  # nothing received yet
    s.update(msg(screen=1, x=0.3, y=0.6), received=10.0)
    assert s.current(10.1) == Dot(1, 0.3, 0.6, True)


def test_unsure_keeps_last_place_in_grey() -> None:
    s = DotState(stale_s=0.5)
    s.update(msg(screen=None, conf=0.5), received=10.0)
    assert s.current(10.0) is None  # unsure before any confident place: nothing to show
    s.update(msg(screen=0, x=0.8, y=0.1), received=10.1)
    s.update(msg(screen=None, x=0.5, y=0.5, conf=0.5), received=10.2)
    assert s.current(10.2) == Dot(0, 0.8, 0.1, False)


def test_dot_hides_without_face_or_messages() -> None:
    s = DotState(stale_s=0.5)
    s.update(msg(), received=10.0)
    assert s.current(10.6) is None  # engine stopped sending
    s.update(msg(face=False, screen=None), received=11.0)
    assert s.current(11.0) is None
    s.update(msg(screen=0, x=0.4), received=11.1)
    assert s.current(11.1) == Dot(0, 0.4, 0.6, True)  # back as soon as the face is


def test_csv_log(tmp_path) -> None:
    log = CsvLog(tmp_path / "gaze" / "run.csv")
    log.write(msg(screen=None, conf=0.5), received=2.5)
    log.write(msg(screen=1, x=0.25), received=2.6)
    log.close()
    with log.path.open() as f:
        rows = list(csv.DictReader(f))
    assert [r["screen"] for r in rows] == ["", "1"]
    assert rows[1]["x"] == "0.2500" and rows[0]["received"] == "2.500"


def test_dot_always_uses_x11_on_linux() -> None:
    import pytest

    from gaze.monitor import qt_platform

    assert qt_platform("linux", {"DISPLAY": ":0"}) == "xcb"
    # a Wayland window could take the focus, so an exported wayland choice is overridden
    assert qt_platform("linux", {"DISPLAY": ":0", "QT_QPA_PLATFORM": "wayland"}) == "xcb"
    with pytest.raises(RuntimeError, match="X11"):
        qt_platform("linux", {"WAYLAND_DISPLAY": "wayland-0"})
    assert qt_platform("win32", {}) is None


def test_csv_rows_reach_the_disk_before_close(tmp_path) -> None:
    log = CsvLog(tmp_path / "run.csv")
    log.write(msg(), received=1.0)
    assert log.path.read_text().count("\n") == 2  # header + row, readable while still open
    log.close()


def test_smoothed_dot_averages_confident_points() -> None:
    from gaze.smoothing import MeanPointSmoother

    s = DotState(stale_s=0.5, smoother=MeanPointSmoother(2, reset_after_s=0.5))
    s.update(msg(x=0.2), received=10.0)
    s.update(msg(x=0.4), received=10.03)
    dot = s.current(10.03)
    assert dot is not None and dot.x == pytest.approx(0.3) and dot.sure


def test_no_face_resets_the_smoother() -> None:
    from gaze.smoothing import MeanPointSmoother

    s = DotState(stale_s=0.5, smoother=MeanPointSmoother(5, reset_after_s=10.0))
    s.update(msg(x=0.2), received=10.0)
    s.update(msg(face=False), received=10.03)
    s.update(msg(x=0.8), received=10.06)
    assert s.current(10.06) == Dot(0, 0.8, 0.6, True)  # not averaged with 0.2


def test_stale_stream_resets_the_smoother() -> None:
    from gaze.smoothing import MeanPointSmoother

    s = DotState(stale_s=0.5, smoother=MeanPointSmoother(5, reset_after_s=10.0))
    s.update(msg(x=0.2), received=10.0)
    assert s.current(11.0) is None
    s.update(msg(x=0.8), received=11.1)
    assert s.current(11.1) == Dot(0, 0.8, 0.6, True)


def test_unsure_keeps_the_smoothed_place_in_grey() -> None:
    from gaze.smoothing import MeanPointSmoother

    s = DotState(stale_s=0.5, smoother=MeanPointSmoother(2, reset_after_s=0.5))
    s.update(msg(x=0.2), received=10.0)
    s.update(msg(x=0.4), received=10.03)
    s.update(msg(screen=None, conf=0.5), received=10.06)
    dot = s.current(10.06)
    assert dot is not None and dot.x == pytest.approx(0.3) and not dot.sure


def test_real_config_has_smoothing_off_by_default() -> None:
    from gaze.config import load_config

    sm = load_config().monitor.smoothing
    assert sm.enabled is False


def test_shown_dot_hides_and_resets_the_ease() -> None:
    from gaze.monitor import shown_dot
    from gaze.smoothing import DisplayEase

    s, ease = DotState(stale_s=0.5), DisplayEase(0.08)
    s.update(msg(x=0.2), received=10.0)
    assert shown_dot(s, ease, 10.0) == Dot(0, 0.2, 0.6, True)
    assert shown_dot(s, ease, 11.0) is None  # stale: hidden
    s.update(msg(x=0.9), received=11.1)
    assert shown_dot(s, ease, 11.1) == Dot(0, 0.9, 0.6, True)  # snapped, no glide from 0.2


def test_shown_dot_glides_towards_the_new_point() -> None:
    from gaze.monitor import shown_dot
    from gaze.smoothing import DisplayEase

    s, ease = DotState(stale_s=0.5), DisplayEase(0.08)
    s.update(msg(x=0.2), received=10.0)
    shown_dot(s, ease, 10.0)
    s.update(msg(x=0.8), received=10.03)
    dot = shown_dot(s, ease, 10.03 + 1 / 60)
    assert dot is not None and 0.2 < dot.x < 0.8
    assert shown_dot(s, None, 10.05) == Dot(0, 0.8, 0.6, True)  # no ease: as is


def test_shown_dot_keeps_the_grey_ring_unsure() -> None:
    from gaze.monitor import shown_dot
    from gaze.smoothing import DisplayEase

    s, ease = DotState(stale_s=0.5), DisplayEase(0.08)
    s.update(msg(x=0.2), received=10.0)
    shown_dot(s, ease, 10.0)
    s.update(msg(screen=None, conf=0.5), received=10.03)
    dot = shown_dot(s, ease, 10.04)
    assert dot is not None and dot.sure is False and dot.x == 0.2
