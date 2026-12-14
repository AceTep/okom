"""Typing trigger: focus moves to where the user looks when they start typing.

Instead of switching after a dwell, gaze only marks a target; the first key
press after a pause in typing moves focus there. A burst of typing switches at
most once, so a glance at another window while writing changes nothing (the
Midas touch problem of dwell-only switching).

A burst starts "pending": until a window has been looked at long enough (at most
late_look_s after the burst began) its keys may still move focus, once. If the
user was already looking at the focused window the burst is resolved at once and
never moves. Only the key that starts a burst is ever held: if the gaze is just
settling on another window it waits up to settle_hold_s for the look to be long
enough. The focus switch then gets hold_max_s on top. Later keys of the burst
never wait; they only switch if the look has become long enough by then. A key
held down (autorepeat) keeps a burst alive but never starts, holds or switches.

That first key must not land in the old window, so the keyboard reader holds it
until focus has moved, then lets it through; other keys pass at once.
Pure logic here; reading and re-sending keys is platform
code in app/backends/keys_*.py. Only the moment of a key press is used, never
which key it was.
"""

from __future__ import annotations

import logging
import threading
import time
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

    def current(self, now: float) -> Hashable | None:
        """The window looked at most recently, however briefly; None if the gaze is stale."""
        if self._target is None or self._last is None or now - self._last > self.fresh_s:
            return None
        return self._target

    def stable(self, now: float) -> Hashable | None:
        if self._target is None or self._last is None:
            return None
        if now - self._last > self.fresh_s or self._last - self._since < self.look_s:
            return None
        return self._target


@dataclass
class TypingTrigger:
    """Shared between two threads. The gaze loop calls gaze() and set_active() (and preview()
    for the hint frame); the keyboard thread calls begin()/on_key_press(), poll() and
    on_key_repeat(). All state is guarded by one lock, never held while waiting."""

    cfg: TypingConfig
    settle_s: float  # after our own switch, the window list may lag this long (target.settle_s)
    _tracker: LookTracker = field(init=False)
    _active: Hashable | None = None
    _switched: tuple[Hashable, float] | None = None  # (target, time) of our latest switch
    _last_key: float = float("-inf")
    _burst_start: float = float("-inf")
    _pending: bool = False  # the burst has not yet been resolved (switched or ruled out)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        self._tracker = LookTracker(self.cfg.look_s, self.cfg.fresh_s)

    def gaze(self, t: float, target: Hashable | None) -> None:
        with self._lock:
            self._tracker.update(t, target)

    def set_active(self, target: Hashable | None, now: float) -> None:
        """What has focus now, as the window list says. After our own switch a stale list is
        ignored until it reports the target or settle_s has passed."""
        with self._lock:
            if self._switched is not None:
                switched, at = self._switched
                if target != switched and now - at <= self.settle_s:
                    return
                self._switched = None
            self._active = target

    def preview(self, now: float) -> Hashable | None:
        """The window the next start of typing would move focus to, for the on-screen hint:
        looked at long enough and not the one that has focus; None to show nothing."""
        with self._lock:
            target = self._tracker.stable(now)
            return None if target == self._active else target

    def _settling(self, now: float) -> bool:
        """True while the gaze is moving onto another window that is not yet looked at long
        enough, in a burst that may still switch; caller holds the lock."""
        if not self._pending or now - self._burst_start > self.cfg.late_look_s:
            return False
        current = self._tracker.current(now)
        return current is not None and current != self._active and self._tracker.stable(now) is None

    def _resolve(self, now: float) -> Hashable | None:
        """The pending burst's decision; caller holds the lock."""
        if not self._pending:
            return None  # mid-burst, or already resolved: never move
        if now - self._burst_start > self.cfg.late_look_s:
            self._pending = False
            return None
        target = self._tracker.stable(now)
        if target is None:
            return None  # still settling, ask again on the next key
        self._pending = False
        if target == self._active:
            return None
        self._active, self._switched = target, (target, now)  # until the list confirms it
        return target

    def begin(self, now: float) -> tuple[Hashable | None, bool]:
        """A key press: (target to focus before the key, hold the key while the gaze settles).
        The hold is only asked for the key that starts the burst."""
        with self._lock:
            starts = now - self._last_key >= self.cfg.pause_s
            if starts:
                self._burst_start, self._pending = now, True
            self._last_key = max(self._last_key, now)
            target = self._resolve(now)
            return target, starts and target is None and self._settling(now)

    def on_key_press(self, now: float) -> Hashable | None:
        """The target to focus before this key is delivered, or None to let it through."""
        return self.begin(now)[0]

    def on_key_repeat(self, now: float) -> None:
        """A key held down: counts as typing for the burst timing, nothing else."""
        with self._lock:
            self._last_key = max(self._last_key, now)

    def poll(self, now: float) -> tuple[Hashable | None, bool]:
        """Re-evaluate the key being held: (target, still settling), decided together under
        one lock so a look that just became long enough cannot be missed. Starts no burst."""
        with self._lock:
            target = self._resolve(now)
            return target, target is None and self._settling(now)


POLL_S = 0.015  # how often a held key re-checks the gaze


def hold_and_switch(
    trigger: TypingTrigger,
    now: float,
    switch: Callable[[Hashable], bool],
    settle_hold_s: float,
    hold_max_s: float,
    *,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> Hashable | None:
    """Called by the keyboard thread before it passes a key press on.

    If this press starts typing towards another window, focus that window first,
    waiting at most hold_max_s so a slow compositor never stalls the keyboard.
    If it starts a burst while the gaze is still settling on another window, the key
    first waits up to settle_hold_s (counted from now, on the clock that stamps key
    presses and gaze samples) for the look to become long enough. Worst case the key is
    held settle_hold_s + hold_max_s. Keys pressed meanwhile wait in the kernel's
    buffer, so their order is kept."""
    target, hold = trigger.begin(now)
    if target is None and hold:
        deadline = now + settle_hold_s
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                log.warning("typing trigger: gaze did not settle in %.0f ms", settle_hold_s * 1000)
                break
            sleep(min(POLL_S, remaining))
            target, settling = trigger.poll(clock())
            if target is not None or not settling:
                break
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
        log.warning(
            "typing trigger: focus switch to %s slow, over %.0f ms", target, hold_max_s * 1000
        )
    return target
