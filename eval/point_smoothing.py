"""Jitter and lag of the smoothed gaze dot, from a `gaze.monitor --csv` recording.

    python -m eval.point_smoothing [CSV] [--screen-px 1920x1080] [--jump-px 250]

Record first: run OKOM (or gaze.main), start `python -m gaze.monitor --csv`,
look at a few spots around the screens for about a minute, holding each for
~2 s and jumping between them. The same point smoothers the dot uses run
offline over the raw (normalised) points, with and without the display
easing, and every candidate is shown on the same 60 Hz grid.

- jitter: how far the shown dot travels per second while the gaze rests
  (px/s), and its RMS distance from the middle of the spot (px).
- lag: time from the start of a jump until the shown dot is within 20 % of
  the jump distance of the new spot. Jumps are found once, from the raw
  points, so every candidate is judged on the same ones; a jump the dot does
  not reach before the next one or the end of the segment is "unsettled".

A fixation starts FIX_MARGIN_S after the dot has settled on a spot, so the
transition (which smoothing slows down on purpose) does not count as jitter.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import logging
import math
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from gaze.config import load_config
from gaze.smoothing import (
    DisplayEase,
    MeanPointSmoother,
    NoPointSmoothing,
    OneEuroPointSmoother,
    PointSmoother,
)

log = logging.getLogger("eval.point_smoothing")

GAZE_DIR = Path(__file__).resolve().parent.parent / "data" / "gaze"

# Evaluation parameters (not runtime config).
JUMP_WINDOW = 5  # W: medians of this many raw samples describe the old and the new spot
SETTLE_FRACTION = 0.2  # settled: within this share of the jump distance of the new spot
FIX_MARGIN_S = 0.3  # a fixation starts this long after the dot settled
DISPLAY_HZ = 60.0
MEAN_NS = (3, 5, 8, 12, 15)
ONE_EURO = ((0.5, 5.0), (1.0, 0.5))  # (min_cutoff_hz, beta)
D_CUTOFF_HZ = 1.0
_EPS = 1e-9

Point = tuple[float, float]
Factory = Callable[[], PointSmoother]


@dataclass(frozen=True, slots=True)
class Sample:
    t: float
    screen: int
    x: float  # normalised 0..1, like the live dot
    y: float
    face: bool = True


@dataclass(frozen=True, slots=True)
class Jump:
    index: int  # first raw sample closer to the new spot
    start: Point  # old spot (px)
    target: Point  # new spot (px)


@dataclass(frozen=True, slots=True)
class Result:
    name: str
    jitter_px_s: float | None
    rms_px: float | None
    lag_ms: float | None
    jumps: int
    unsettled: int


def read_samples(path: Path) -> list[Sample]:
    """Rows with a face and a screen, plus no-face rows (they end a segment)."""
    out = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if row["face"] != "1":
                out.append(Sample(float(row["t"]), -1, 0.0, 0.0, face=False))
            elif row["screen"] != "":
                out.append(
                    Sample(float(row["t"]), int(row["screen"]), float(row["x"]), float(row["y"]))
                )
    return out


def split_segments(samples: list[Sample], gap_s: float) -> list[list[Sample]]:
    """A new segment on a screen change, a time gap or a no-face row (the dot resets there)."""
    segments: list[list[Sample]] = []
    current: list[Sample] = []
    for s in samples:
        if not s.face:
            current = []
            continue
        if current and (s.screen != current[-1].screen or not 0 <= s.t - current[-1].t <= gap_s):
            current = []
        if not current:
            segments.append(current)
        current.append(s)
    return segments


def _median_point(points: list[Point]) -> Point:
    return statistics.median(p[0] for p in points), statistics.median(p[1] for p in points)


def find_jumps(raw: list[Point], jump_px: float, window: int = JUMP_WINDOW) -> list[Jump]:
    """Jumps in raw points (px): the onset, the old spot and the new spot after the ramp.

    A jump is where the median of `window` samples differs from the median of the
    `window` samples after the next `window`, by more than jump_px. The onset is the
    first sample of the transition closer to the new spot than to the old one; the new
    spot is measured after it (so a slow ramp counts once, at its end)."""
    jumps: list[Jump] = []
    i = window
    while i + 2 * window <= len(raw):
        before = _median_point(raw[i - window : i])
        after = _median_point(raw[i + window : i + 2 * window])
        if math.dist(before, after) <= jump_px:
            i += 1
            continue
        onset = next(
            j
            for j in range(i - window, i + 2 * window)
            if math.dist(raw[j], after) < math.dist(raw[j], before)
        )
        if onset + 2 * window > len(raw):
            break  # no room to measure the new spot
        target = _median_point(raw[onset + window : onset + 2 * window])
        jumps.append(Jump(onset, before, target))
        i = onset + 2 * window
    return jumps


def display_ticks(
    times: list[float], smoothed: list[Point], ease_s: float | None, hz: float = DISPLAY_HZ
) -> list[tuple[float, Point]]:
    """What the dot shows on a uniform display grid (normalised points).

    Without easing the latest smoothed sample is held; with easing the DisplayEase
    of the live monitor is stepped on the same grid towards it."""
    ease = DisplayEase(ease_s) if ease_s is not None else None
    out: list[tuple[float, Point]] = []
    t0 = times[0]
    for k in range(int((times[-1] - t0) * hz + _EPS) + 1):
        t = t0 + k / hz
        held = smoothed[bisect.bisect_right(times, t + _EPS) - 1]
        if ease is None:
            out.append((t, held))
            continue
        ease.set_target(0, *held)
        shown = ease.step(t)
        assert shown is not None
        out.append((t, (shown[1], shown[2])))
    return out


def _px(p: Point, screen_px: tuple[int, int]) -> Point:
    return p[0] * screen_px[0], p[1] * screen_px[1]


def evaluate(
    segments: list[list[Sample]],
    jumps: list[list[Jump]],
    name: str,
    make_smoother: Factory,
    ease_s: float | None,
    screen_px: tuple[int, int],
    hz: float = DISPLAY_HZ,
) -> Result:
    """Jitter and lag of one candidate; jumps[i] are the jumps of segments[i] (from raw)."""
    path = duration = sq = 0.0
    n_ticks = 0
    lags: list[float] = []
    n_jumps = unsettled = 0
    for seg, seg_jumps in zip(segments, jumps, strict=True):
        times = [s.t for s in seg]
        raw = [_px((s.x, s.y), screen_px) for s in seg]
        smoother = make_smoother()
        smoothed = [smoother(s.t, s.screen, s.x, s.y) for s in seg]
        ticks = display_ticks(times, smoothed, ease_s, hz)
        tick_t = [t for t, _ in ticks]
        shown = [_px(p, screen_px) for _, p in ticks]
        t_end = tick_t[-1] + _EPS
        fix_start = times[0]
        for k, jump in enumerate(seg_jumps):
            n_jumps += 1
            onset = times[jump.index]
            next_onset = times[seg_jumps[k + 1].index] if k + 1 < len(seg_jumps) else t_end
            limit = SETTLE_FRACTION * math.dist(jump.start, jump.target)
            settle = next(
                (
                    t
                    for t, p in zip(tick_t, shown, strict=True)
                    if onset <= t < next_onset and math.dist(p, jump.target) <= limit
                ),
                None,
            )
            path_s, dur_s, sq_s, n_s = _fixation(times, raw, tick_t, shown, fix_start, onset, hz)
            path, duration, sq, n_ticks = path + path_s, duration + dur_s, sq + sq_s, n_ticks + n_s
            if settle is None:
                unsettled += 1
                fix_start = None  # no fixation until the next jump
                continue
            lags.append((settle - onset) * 1000.0)
            fix_start = settle + FIX_MARGIN_S
        path_s, dur_s, sq_s, n_s = _fixation(times, raw, tick_t, shown, fix_start, t_end, hz)
        path, duration, sq, n_ticks = path + path_s, duration + dur_s, sq + sq_s, n_ticks + n_s
    return Result(
        name,
        path / duration if duration > 0 else None,
        math.sqrt(sq / n_ticks) if n_ticks else None,
        statistics.median(lags) if lags else None,
        n_jumps,
        unsettled,
    )


def _fixation(
    times: list[float],
    raw: list[Point],
    tick_t: list[float],
    shown: list[Point],
    start: float | None,
    end: float,
    hz: float,
) -> tuple[float, float, float, int]:
    """(path length, duration, summed squared distance from the centre, ticks) in [start, end)."""
    if start is None:
        return 0.0, 0.0, 0.0, 0
    a, b = bisect.bisect_left(tick_t, start - _EPS), bisect.bisect_left(tick_t, end - _EPS)
    if b - a < 2:
        return 0.0, 0.0, 0.0, 0
    pts = shown[a:b]
    in_raw = [p for t, p in zip(times, raw, strict=True) if start - _EPS <= t < end - _EPS]
    centre = _median_point(in_raw or pts)
    path = sum(math.dist(p, q) for p, q in zip(pts, pts[1:], strict=False))
    return path, (len(pts) - 1) / hz, sum(math.dist(p, centre) ** 2 for p in pts), len(pts)


def candidates(reset_after_s: float) -> list[tuple[str, Factory]]:
    """(name, factory of a fresh smoother); the same ones the dot can use."""
    out: list[tuple[str, Factory]] = [("raw", NoPointSmoothing)]
    for n in MEAN_NS:
        out.append((f"mean n={n}", lambda n=n: MeanPointSmoother(n, reset_after_s)))
    for cutoff, beta in ONE_EURO:
        out.append(
            (
                f"one_euro {cutoff}/{beta}",
                lambda c=cutoff, b=beta: OneEuroPointSmoother(c, b, D_CUTOFF_HZ, reset_after_s),
            )
        )
    return out


def compare(
    segments: list[list[Sample]],
    jump_px: float,
    screen_px: tuple[int, int],
    ease_s: float,
    reset_after_s: float,
) -> list[Result]:
    jumps = [
        find_jumps([_px((s.x, s.y), screen_px) for s in seg], jump_px)  # once, from raw
        for seg in segments
    ]
    results = []
    for name, factory in candidates(reset_after_s):
        results.append(evaluate(segments, jumps, name, factory, None, screen_px))
        results.append(evaluate(segments, jumps, f"{name} +ease", factory, ease_s, screen_px))
    return results


def format_table(results: list[Result]) -> list[str]:
    def cell(value: float | None, digits: int) -> str:
        return "-" if value is None else f"{value:.{digits}f}"

    width = max(len(r.name) for r in results + [Result("candidate", None, None, None, 0, 0)])
    lines = [
        f"{'candidate':<{width}}  {'jitter px/s':>11}  {'rms px':>6}  {'lag ms':>6}"
        f"  {'jumps':>5}  {'unsettled':>9}"
    ]
    for r in results:
        lines.append(
            f"{r.name:<{width}}  {cell(r.jitter_px_s, 1):>11}  {cell(r.rms_px, 1):>6}"
            f"  {cell(r.lag_ms, 0):>6}  {r.jumps:>5}  {r.unsettled:>9}"
        )
    return lines


def parse_px(text: str) -> tuple[int, int]:
    try:
        w, h = (int(v) for v in text.lower().split("x"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected WIDTHxHEIGHT, got {text!r}") from None
    return w, h


def newest_csv(directory: Path = GAZE_DIR) -> Path | None:
    files = sorted(directory.glob("*.csv")) if directory.exists() else []
    return files[-1] if files else None


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description="Compare gaze dot smoothers (jitter and lag).")
    parser.add_argument("csv", nargs="?", type=Path, help="default: newest file in data/gaze/")
    parser.add_argument(
        "--screen-px",
        type=parse_px,
        default=(1920, 1080),
        help="WIDTHxHEIGHT used for every screen (default 1920x1080)",
    )
    parser.add_argument("--jump-px", type=float, default=250.0)
    args = parser.parse_args()
    path = args.csv or newest_csv()
    if path is None:
        raise SystemExit(
            "No recording in data/gaze/. Run OKOM (or gaze.main) and `python -m gaze.monitor "
            "--csv`, then look at a few spots around the screens, holding each ~2 s and "
            "jumping between them, for about a minute."
        )
    sm = load_config().monitor.smoothing
    samples = read_samples(path)
    segments = split_segments(samples, sm.reset_after_s)
    log.info(
        "%s: %d samples, %d segments, ease %.2f s, jump > %.0f px",
        path,
        sum(s.face for s in samples),
        len(segments),
        sm.ease_s,
        args.jump_px,
    )
    for line in format_table(
        compare(segments, args.jump_px, args.screen_px, sm.ease_s, sm.reset_after_s)
    ):
        log.info(line)


if __name__ == "__main__":
    main()
