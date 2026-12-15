"""Point smoothers for the gaze dot and the display easing (no Qt, no camera)."""

import math
from dataclasses import replace

import pytest

from gaze.config import load_config
from gaze.smoothing import (
    DisplayEase,
    MeanPointSmoother,
    NoPointSmoothing,
    OneEuroPointSmoother,
    make_point_smoother,
)


def test_mean_averages_the_last_n() -> None:
    s = MeanPointSmoother(3, reset_after_s=0.5)
    out = [s(i * 0.03, 0, float(v), 0.0) for i, v in enumerate([0, 3, 6, 9])]
    assert out[0] == (0.0, 0.0)
    assert out[1][0] == pytest.approx(1.5)
    assert out[2][0] == pytest.approx(3.0)
    assert out[3][0] == pytest.approx(6.0)  # mean of 3, 6, 9


def test_mean_resets_on_screen_change_gap_and_backwards_time() -> None:
    s = MeanPointSmoother(5, reset_after_s=0.5)
    s(0.0, 0, 0.0, 0.0)
    assert s(0.03, 1, 1.0, 1.0) == (1.0, 1.0)  # other screen
    s(0.06, 1, 0.0, 0.0)
    assert s(1.0, 1, 0.4, 0.4) == (0.4, 0.4)  # gap longer than reset_after_s
    s(1.03, 1, 0.0, 0.0)
    assert s(0.5, 1, 0.8, 0.8) == (0.8, 0.8)  # time went backwards


def test_mean_rejects_n_below_one() -> None:
    with pytest.raises(ValueError):
        MeanPointSmoother(0, 0.5)


def test_one_euro_resets_on_screen_change() -> None:
    s = OneEuroPointSmoother(0.5, 5.0, 1.0, 0.5)
    s(0.0, 0, 0.1, 0.1)
    s(0.03, 0, 0.1, 0.1)
    assert s(0.06, 1, 0.9, 0.9) == (0.9, 0.9)


def test_no_smoothing_is_identity() -> None:
    assert NoPointSmoothing()(1.0, 2, 0.3, 0.7) == (0.3, 0.7)


def test_make_point_smoother_picks_by_kind() -> None:
    sm = load_config().monitor.smoothing
    assert isinstance(make_point_smoother(replace(sm, kind="none")), NoPointSmoothing)
    assert isinstance(make_point_smoother(replace(sm, kind="mean")), MeanPointSmoother)
    assert isinstance(make_point_smoother(replace(sm, kind="one_euro")), OneEuroPointSmoother)
    with pytest.raises(ValueError, match="kind"):
        make_point_smoother(replace(sm, kind="median"))


def test_ease_snaps_first_then_glides_and_converges() -> None:
    e = DisplayEase(0.08)
    e.set_target(0, 0.0, 0.0)
    assert e.step(0.0) == (0, 0.0, 0.0)
    e.set_target(0, 1.0, 0.0)
    _, x, _ = e.step(1 / 60)
    assert 0.0 < x < 1.0
    expected = 1 - math.exp(-(1 / 60) / 0.08)
    assert x == pytest.approx(expected)
    for i in range(2, 200):
        out = e.step(i / 60)
    assert out[1] == pytest.approx(1.0, abs=1e-6)


def test_ease_snaps_on_screen_change_and_after_reset() -> None:
    e = DisplayEase(0.08)
    e.set_target(0, 0.2, 0.2)
    e.step(0.0)
    e.set_target(1, 0.9, 0.9)
    assert e.step(0.016) == (1, 0.9, 0.9)
    e.reset()
    assert e.step(0.03) is None
    e.set_target(1, 0.1, 0.1)
    assert e.step(0.05) == (1, 0.1, 0.1)


def test_ease_with_zero_time_constant_always_snaps() -> None:
    e = DisplayEase(0.0)
    e.set_target(0, 0.0, 0.0)
    e.step(0.0)
    e.set_target(0, 1.0, 1.0)
    assert e.step(0.016) == (0, 1.0, 1.0)


def test_ease_ignores_time_going_backwards() -> None:
    e = DisplayEase(0.08)
    e.set_target(0, 0.0, 0.0)
    e.step(1.0)
    e.set_target(0, 1.0, 0.0)
    assert e.step(0.5) == (0, 0.0, 0.0)  # dt clamped to 0: no move


def test_one_euro_same_timestamp_returns_the_previous_output() -> None:
    s = OneEuroPointSmoother(0.5, 5.0, 1.0, 0.5)
    s(0.0, 0, 0.2, 0.2)
    prev = s(0.03, 0, 0.3, 0.3)
    assert s(0.03, 0, 0.9, 0.9) == prev  # not a snap to the raw point


def test_ease_snaps_when_closer_than_epsilon() -> None:
    e = DisplayEase(0.08)
    e.set_target(0, 0.0, 0.0)
    e.step(0.0)
    e.set_target(0, 5e-5, 0.0)
    assert e.step(0.016) == (0, 5e-5, 0.0)
