"""Typing trigger: focus moves to where the user looks when they start typing.

Instead of switching after a dwell, gaze only marks a target; the first key
press after a pause in typing moves focus there. Within a burst of typing focus
never moves, so a glance at another window while writing changes nothing
(the Midas touch problem of dwell-only switching).

That first key must not land in the old window, so the keyboard reader holds it
until focus has moved (at most hold_max_s), then lets it through; every other
key passes at once. Pure logic here; reading and re-sending keys is platform
code in app/backends/keys_*.py. Only the moment of a key press is used, never
which key it was.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field

from app.config import TypingConfig

log = logging.getLogger(__name__)


@dataclass
class LookTracker:
    """The target the gaze has rested on for at least look_s, if the gaze is current."""

    look_s: float
    fresh_s: float  # no gaze sample for this long: nothing is looked at
    _target: Hashable | None = None
    _since: float = 0.0
    _last: float | None = None

    def update(self, t: float, target: Hashable | None) -> None:
        """One usable gaze sample; None (a border, the desktop) keeps the current look."""
        if target is None:
            return
        if target != self._target:
            self._target, self._since = target, t
        self._last = t

    def stable(self, now: float) -> Hashable | None:
        if self._target is None or self._last is None:
            return None
        if now - self._last > self.fresh_s or self._last - self._since < self.look_s:
            return None
        return self._target


@dataclass
class TypingTrigger:
    """Shared between the gaze loop (gaze, set_active) and the keyboard thread (on_key_press)."""

    cfg: TypingConfig
    _tracker: LookTracker = field(init=False)
    _active: Hashable | None = None
    _last_key: float = float("-inf")
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        self._tracker = LookTracker(self.cfg.look_s, self.cfg.fresh_s)

    def gaze(self, t: float, target: Hashable | None) -> None:
        with self._lock:
            self._tracker.update(t, target)

    def set_active(self, target: Hashable | None) -> None:
        """What has focus now, as the window list says."""
        with self._lock:
            self._active = target

    def preview(self, now: float) -> Hashable | None:
        """The window the next start of typing would move focus to, for the on-screen hint:
        looked at long enough and not the one that has focus; None to show nothing."""
        with self._lock:
            target = self._tracker.stable(now)
            return None if target == self._active else target

    def on_key_press(self, now: float) -> Hashable | None:
        """The target to focus before this key is delivered, or None to let it through."""
        with self._lock:
            starts = now - self._last_key >= self.cfg.pause_s
            self._last_key = now
            if not starts:
                return None  # in the middle of typing: never move
            target = self._tracker.stable(now)
            if target is None or target == self._active:
                return None
            self._active = target  # until the window list confirms it
            return target


def hold_and_switch(
    trigger: TypingTrigger, now: float, switch: Callable[[Hashable], bool], hold_max_s: float
) -> Hashable | None:
    """Called by the keyboard thread before it passes a key press on.

    If this press starts typing towards another window, focus that window first,
    waiting at most hold_max_s so a slow compositor never stalls the keyboard.
    Keys pressed meanwhile wait in the kernel's buffer, so their order is kept."""
    target = trigger.on_key_press(now)
    if target is None:
        return None
    done = threading.Event()

    def work() -> None:
        try:
            switch(target)
        except Exception:
            log.exception("typing trigger: focus %s failed", target)
        finally:
            done.set()

    threading.Thread(target=work, name="typing-switch", daemon=True).start()
    if not done.wait(hold_max_s):
        log.warning("typing trigger: focus %s took over %.0f ms", target, hold_max_s * 1000)
    return target
