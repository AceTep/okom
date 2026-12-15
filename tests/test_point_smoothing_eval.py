"""Offline comparison of dot smoothers on synthetic signals (no camera)."""

import random

import pytest

from eval.point_smoothing import (
    Sample,
    candidates,
    compare,
    evaluate,
    find_jumps,
    format_table,
    split_segments,
)

HZ = 30.0
PX = (1000, 1000)  # 1 normalised unit = 1000 px
EASE_S = 0.08


def signal(
    steps: list[tuple[int, float]], n: int, noise: float = 0.0, ramp: int = 0, seed: int = 1
) -> list[Sample]:
    """Spot x changes at the given indices (index, new x); y fixed; ramp samples in between."""
    rng = random.Random(seed)
    out = []
    x = steps[0][1]
    for i in range(n):
        for idx, nx in steps[1:]:
            if idx <= i < idx + ramp:
                x = x + (nx - x) * 0.5 if ramp > 1 and i < idx + ramp - 1 else nx
            elif i == idx + ramp:
                x = nx
        if ramp == 0:
            x = [nx for idx, nx in steps if idx <= i][-1]
        out.append(Sample(i / HZ, 0, x + rng.gauss(0, noise), 0.5 + rng.gauss(0, noise)))
    return out


def noisy() -> list[Sample]:
    return signal([(0, 0.2), (60, 0.8)], 150, noise=0.01)


def run(samples: list[Sample], name: str, ease_s=None):
    seg = split_segments(samples, 0.5)
    jumps = [find_jumps([(s.x * PX[0], s.y * PX[1]) for s in g], 250.0) for g in seg]
    factory = dict(candidates(0.5))[name]
    return evaluate(seg, jumps, name, factory, ease_s, PX)


def test_clean_step_has_onset_and_target() -> None:
    raw = [(200.0, 500.0)] * 60 + [(800.0, 500.0)] * 60
    (jump,) = find_jumps(raw, 250.0)
    assert jump.index == 60
    assert jump.target == pytest.approx((800.0, 500.0))
    assert jump.start == pytest.approx((200.0, 500.0))


def test_a_ramp_is_one_jump_with_the_target_at_its_end() -> None:
    ramp = [(200.0 + 100 * k, 500.0) for k in range(1, 7)]  # 300 .. 800
    raw = [(200.0, 500.0)] * 60 + ramp[:-1] + [(800.0, 500.0)] * 60
    jumps = find_jumps(raw, 250.0)
    assert len(jumps) == 1
    assert jumps[0].target == pytest.approx((800.0, 500.0))


def test_raw_lag_is_about_a_frame_and_mean_lags_more() -> None:
    raw, mean = run(noisy(), "raw"), run(noisy(), "mean n=8")
    assert raw.jumps == mean.jumps == 1 and raw.unsettled == mean.unsettled == 0
    assert raw.lag_ms <= 1000 / 60 + 1
    assert mean.lag_ms > raw.lag_ms + 100


def test_smoothers_reduce_jitter() -> None:
    raw = run(noisy(), "raw")
    assert run(noisy(), "mean n=8").jitter_px_s < raw.jitter_px_s / 2
    assert run(noisy(), "one_euro 0.5/5.0").jitter_px_s < raw.jitter_px_s * 0.8
    assert run(noisy(), "raw", EASE_S).jitter_px_s < raw.jitter_px_s


def test_fixations_exclude_the_transition() -> None:
    clean = signal([(0, 0.2), (60, 0.8)], 180)  # no noise: only the step
    r = run(clean, "mean n=15")
    assert r.jitter_px_s == pytest.approx(0.0, abs=1e-6)
    assert r.rms_px == pytest.approx(0.0, abs=1e-6)


def test_unsettled_jump_is_counted_not_dropped() -> None:
    short = signal([(0, 0.2), (60, 0.8)], 70)  # the segment ends right after the jump
    r = run(short, "mean n=15")
    assert r.jumps == 1 and r.unsettled == 1 and r.lag_ms is None


def test_segments_split_on_screen_change_gap_and_no_face() -> None:
    a = [Sample(0.0, 0, 0.1, 0.1), Sample(0.03, 0, 0.1, 0.1), Sample(0.06, 1, 0.1, 0.1)]
    assert [len(s) for s in split_segments(a, 0.5)] == [2, 1]
    b = [Sample(0.0, 0, 0.1, 0.1), Sample(1.0, 0, 0.1, 0.1)]
    assert len(split_segments(b, 0.5)) == 2
    c = [
        Sample(0.0, 0, 0.1, 0.1),
        Sample(0.03, -1, 0.0, 0.0, face=False),
        Sample(0.06, 0, 0.1, 0.1),
    ]
    assert [len(s) for s in split_segments(c, 0.5)] == [1, 1]


def test_jump_count_is_the_same_for_every_candidate() -> None:
    seg = split_segments(noisy(), 0.5)
    results = compare(seg, 250.0, PX, EASE_S, 0.5)
    assert len({(r.jumps) for r in results}) == 1
    assert results[0].name == "raw" and "candidate" in format_table(results)[0]
