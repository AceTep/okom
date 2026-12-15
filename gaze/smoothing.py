"""One Euro filter (Casiez, Roussel, Vogel, CHI 2012) for a feature vector.

Low-pass filter whose cutoff rises with speed: strong smoothing while the
signal is steady (removes jitter), little smoothing during fast movement
(keeps latency low). Applied per dimension.

Below the filter: smoothers for the gaze dot (display only, used by
gaze.monitor; app/ never sees them) and the easing of the drawn dot.
"""

from __future__ import annotations

import math
from collections import deque
from typing import TYPE_CHECKING, Protocol

import numpy as np

if TYPE_CHECKING:
    from gaze.config import PointSmoothingConfig


def _alpha(cutoff_hz: float, dt: float) -> float:
    tau = 1.0 / (2 * math.pi * cutoff_hz)
    return 1.0 / (1.0 + tau / dt)


class OneEuroFilter:
    def __init__(
        self, min_cutoff_hz: float, beta: float, d_cutoff_hz: float, reset_after_s: float = 0.5
    ) -> None:
        self.min_cutoff = min_cutoff_hz
        self.beta = beta
        self.d_cutoff = d_cutoff_hz
        self.reset_after = reset_after_s
        self._t: float | None = None
        self._x: np.ndarray | None = None
        self._dx: np.ndarray | None = None

    def reset(self) -> None:
        self._t = self._x = self._dx = None

    def __call__(self, t: float, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if self._t is None or t - self._t > self.reset_after or t <= self._t:
            # first sample, a long gap (face lost) or time going backwards: start over
            self._t, self._x, self._dx = t, x.copy(), np.zeros_like(x)
            return x.copy()
        dt = t - self._t
        dx = (x - self._x) / dt
        a_d = _alpha(self.d_cutoff, dt)
        self._dx = a_d * dx + (1 - a_d) * self._dx
        cutoff = self.min_cutoff + self.beta * np.abs(self._dx)
        tau = 1.0 / (2 * math.pi * cutoff)
        a = 1.0 / (1.0 + tau / dt)
        self._x = a * x + (1 - a) * self._x
        self._t = t
        return self._x.copy()


# The drawn dot snaps to its target when closer than this (normalised), so it
# stops repainting once settled instead of creeping for ever.
EASE_SNAP_DISTANCE = 1e-4


class PointSmoother(Protocol):
    """Smooths the gaze point of one screen; x, y are normalised 0..1."""

    def __call__(self, t: float, screen: int, x: float, y: float) -> tuple[float, float]: ...

    def reset(self) -> None: ...


class NoPointSmoothing:
    def __call__(self, t: float, screen: int, x: float, y: float) -> tuple[float, float]:
        return x, y

    def reset(self) -> None:
        pass


class MeanPointSmoother:
    """Mean of the last n points; starts over on another screen, after a gap or backwards time."""

    def __init__(self, n: int, reset_after_s: float) -> None:
        if n < 1:
            raise ValueError(f"mean_n must be >= 1, got {n}")
        self.reset_after = reset_after_s
        self._points: deque[tuple[float, float]] = deque(maxlen=n)
        self._t: float | None = None
        self._screen: int | None = None

    def reset(self) -> None:
        self._points.clear()
        self._t = self._screen = None

    def __call__(self, t: float, screen: int, x: float, y: float) -> tuple[float, float]:
        if self._t is not None and (
            screen != self._screen or t - self._t > self.reset_after or t < self._t
        ):
            self._points.clear()
        self._t, self._screen = t, screen
        self._points.append((x, y))
        n = len(self._points)
        return sum(p[0] for p in self._points) / n, sum(p[1] for p in self._points) / n


class OneEuroPointSmoother:
    """One Euro filter on (x, y); another screen starts over."""

    def __init__(
        self, min_cutoff_hz: float, beta: float, d_cutoff_hz: float, reset_after_s: float
    ) -> None:
        self._filter = OneEuroFilter(min_cutoff_hz, beta, d_cutoff_hz, reset_after_s)
        self._screen: int | None = None
        self._last: tuple[float, tuple[float, float]] | None = None  # (t, output)

    def reset(self) -> None:
        self._filter.reset()
        self._screen = self._last = None

    def __call__(self, t: float, screen: int, x: float, y: float) -> tuple[float, float]:
        if screen != self._screen:
            self._filter.reset()
            self._screen = screen
        elif self._last is not None and t == self._last[0]:
            return self._last[1]  # the filter would restart on a repeated timestamp
        out = self._filter(t, np.array([x, y]))
        result = (float(out[0]), float(out[1]))
        self._last = (t, result)
        return result


def make_point_smoother(cfg: PointSmoothingConfig) -> PointSmoother:
    if cfg.kind == "none":
        return NoPointSmoothing()
    if cfg.kind == "mean":
        return MeanPointSmoother(cfg.mean_n, cfg.reset_after_s)
    if cfg.kind == "one_euro":
        return OneEuroPointSmoother(cfg.min_cutoff_hz, cfg.beta, cfg.d_cutoff_hz, cfg.reset_after_s)
    raise ValueError(f"monitor.smoothing.kind must be none, mean or one_euro, got {cfg.kind!r}")


class DisplayEase:
    """The drawn dot glides towards the smoothed target, one step per rendered frame.

    Messages come at ~30 Hz, frames at ~60 Hz: easing makes the dot move every
    frame instead of in steps. Snaps (no glide) on the first target, on another
    screen and after reset()."""

    def __init__(self, time_constant_s: float) -> None:
        self.tau = time_constant_s
        self._target: tuple[int, float, float] | None = None
        self._shown: tuple[int, float, float] | None = None
        self._last_step: float | None = None
        self._snap = True

    def reset(self) -> None:
        self._target = self._shown = self._last_step = None
        self._snap = True

    def set_target(self, screen: int, x: float, y: float) -> None:
        if self._target is None or screen != self._target[0]:
            self._snap = True
        self._target = (screen, x, y)

    def step(self, now: float) -> tuple[int, float, float] | None:
        if self._target is None:
            return None
        screen, tx, ty = self._target
        if (
            self._snap
            or self._shown is None
            or self.tau <= 0
            or max(abs(tx - self._shown[1]), abs(ty - self._shown[2])) < EASE_SNAP_DISTANCE
        ):
            self._shown = self._target
            self._snap = False
        else:
            dt = max(0.0, now - (self._last_step if self._last_step is not None else now))
            k = 1.0 - math.exp(-dt / self.tau)
            _, sx, sy = self._shown
            self._shown = (screen, sx + (tx - sx) * k, sy + (ty - sy) * k)
        self._last_step = now
        return self._shown
