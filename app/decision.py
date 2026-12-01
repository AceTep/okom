"""Decide when gaze has settled on another target: a screen, or a window.

Pure logic, no I/O: time comes from the message timestamps, so it can be
tested without a camera, a network or windows. The same rules (dwell,
cooldown, gap) apply whatever the target is, a screen index or a window id.
"""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass

from app.config import DecisionConfig
from shared.protocol import GazeMessage


@dataclass
class DwellDecider:
    cfg: DecisionConfig
    current: Hashable | None = None  # target that currently has focus, if known
    _candidate: Hashable | None = None
    _since: float = 0.0
    _last_usable: float | None = None
    _last_switch: float | None = None
    _paused_at: float | None = None  # first None sample of the current run of them

    def set_current(self, target: Hashable | None) -> bool:
        """Focus moved to `target` outside of this decider (click, Alt+Tab, our own switch).

        Returns True if that changed what the decider believed. A dwell towards
        the target that now has focus is pointless, so it is dropped.
        """
        if target == self.current:
            return False
        self.current = target
        if self._candidate == target:
            self._candidate = None
        return True

    def usable(self, msg: GazeMessage) -> bool:
        """Blinks, lost faces, unsure screens and low confidence are skipped."""
        return (
            msg.face and not msg.blink and msg.screen is not None and msg.conf >= self.cfg.min_conf
        )

    def update(self, msg: GazeMessage) -> Hashable | None:
        """Screen mode: the message's screen is the target."""
        if not self.usable(msg):
            return None  # skipped: neither advances nor resets the dwell
        return self.feed(msg.t, msg.screen)

    def feed(self, t: float, target: Hashable | None) -> Hashable | None:
        """One usable sample looking at `target` (None: no clear target, e.g. a window edge).

        Returns the target exactly when focus should move there. A None target is
        skipped like a blink: it neither advances nor resets the dwell, so looking
        across a border does not restart it. The dwell is paused meanwhile: only
        time spent on the candidate itself counts.
        """
        if target is None:
            if self._candidate is not None and self._paused_at is None:
                self._paused_at = t
            return None
        if self._paused_at is not None:
            if target == self._candidate:
                self._since += t - self._paused_at  # the paused stretch does not count
            self._paused_at = None
        if self._last_usable is not None and t - self._last_usable > self.cfg.max_gap_s:
            self._candidate = None
        self._last_usable = t

        if target == self.current:
            self._candidate = None
            return None
        if target != self._candidate:
            self._candidate = target
            self._since = t
        if t - self._since < self.cfg.dwell_s:
            return None
        if self._last_switch is not None and t - self._last_switch < self.cfg.cooldown_s:
            return None
        self.current = self._candidate
        self._candidate = None
        self._last_switch = t
        return self.current
