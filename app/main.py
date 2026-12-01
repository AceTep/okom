"""Application: receive gaze, decide, move keyboard focus.

python -m app.main                  # mode from app/config.yaml (target.mode)
python -m app.main --mode window    # focus the window under the gaze point
python -m app.main --mode screen    # focus the topmost window of the screen looked at
"""

from __future__ import annotations

import argparse
import logging
import time
from collections.abc import Hashable

from app.backends.base import FocusBackend, FocusEvents, Screen, Window
from app.backends.detect import create_backend
from app.config import TARGET_MODES, TargetConfig, load_config
from app.decision import DwellDecider
from app.mapping import focus_candidates, screen_of_active, window_under_gaze
from app.receiver import GazeReceiver
from shared.logs import setup_logging
from shared.protocol import GazeMessage
from shared.signals import sigterm_as_keyboard_interrupt

log = logging.getLogger("app.main")

_IDLE_TIMEOUT_S = 1.0  # no message for this long counts as "gaze stream stopped"
_MAX_FOCUS_TRIES = 3  # windows tried on the target screen before giving up
_ERROR_LOG_EVERY_S = 10.0  # a failing backend is logged once per this, not per sample


def switch_to(backend: FocusBackend, screen_index: int, msg: GazeMessage) -> bool:
    """Focus the topmost window on the screen; fall back to the next ones if refused."""
    screens, windows = backend.snapshot()
    candidates = focus_candidates(screens, windows, screen_index)
    if not candidates:
        log.info("screen %d: already focused or no windows, nothing to do", screen_index)
        return True
    for attempt, target in enumerate(candidates[:_MAX_FOCUS_TRIES], start=1):
        if backend.focus(target.id):
            log.info(
                "screen %d: focus %r [%s] -> ok (%.0f ms after the deciding sample%s)",
                screen_index, target.title, target.screen, (time.time() - msg.t) * 1000,
                f", attempt {attempt}" if attempt > 1 else "",
            )  # fmt: skip
            return True
        log.warning(
            "screen %d: %r refused focus, trying the next window", screen_index, target.title
        )
    log.error("screen %d: no window accepted focus", screen_index)
    return False


def follow_focus(events: FocusEvents, screen_index: dict[str, int], decider: DwellDecider) -> None:
    """Keep the decider in sync when focus moves by click, Alt+Tab or our own switch."""
    name = events.poll()
    if name is None:
        return
    screen = screen_index.get(name)
    if screen is None:
        log.warning("focus moved to unknown output %r (screens changed?)", name)
        return
    if decider.set_current(screen):
        log.info("focus moved to screen %d outside OKOM", screen)


class WindowList:
    """The backend's screens and windows, re-read every refresh_s or when told to.

    Reading them costs a compositor round trip (a few ms on KDE), too much for
    every gaze sample at 30 Hz, and windows rarely move faster than this.
    """

    def __init__(self, backend: FocusBackend, refresh_s: float) -> None:
        self._backend = backend
        self._refresh_s = refresh_s
        self._read_at = float("-inf")
        self.screens: list[Screen] = []
        self.windows: list[Window] = []

    def get(self, now: float) -> tuple[list[Screen], list[Window]]:
        if now - self._read_at >= self._refresh_s:
            self._read_at = now  # also when the read fails: retry after refresh_s, not per sample
            self.screens, self.windows = self._backend.snapshot()
        return self.screens, self.windows

    def invalidate(self) -> None:
        self._read_at = float("-inf")

    def active_id(self) -> str | None:
        return next((w.id for w in self.windows if w.active), None)


def window_target(msg: GazeMessage, lists: WindowList, cfg: TargetConfig) -> Window | None:
    """Window mode: the window the sample points at, None when unclear (see window_under_gaze)."""
    screens, windows = lists.get(time.monotonic())
    return window_under_gaze(screens, windows, msg.screen, msg.x, msg.y, cfg.dead_zone_px)


def switch_to_window(backend: FocusBackend, window: Window, msg: GazeMessage) -> bool:
    ok = backend.focus(window.id)
    log.log(
        logging.INFO if ok else logging.WARNING,
        "window: focus %r [%s] -> %s (%.0f ms after the deciding sample)",
        window.title,
        window.screen,
        "ok" if ok else "refused",
        (time.time() - msg.t) * 1000,
    )
    return ok


def run_screen_mode(backend, receiver, events, decider: DwellDecider, screen_index) -> None:
    receiving = False
    while True:
        if events is not None:
            follow_focus(events, screen_index, decider)
        msg = receiver.recv(timeout=_IDLE_TIMEOUT_S)
        receiving = _report_stream(msg, receiving)
        if msg is None:
            continue
        screen = decider.update(msg)
        if screen is None:
            continue
        try:
            switch_to(backend, screen, msg)
        except Exception:  # keep running if one backend call fails
            log.exception("focus switch to screen %d failed", screen)


def run_window_mode(backend, receiver, events, decider: DwellDecider, cfg: TargetConfig) -> None:
    lists = WindowList(backend, cfg.refresh_s)
    receiving = False
    by_id: dict[Hashable, Window] = {}
    # (window, time) of our own last switch until the window list shows it as active:
    # right after a switch the compositor may still report the old window, and
    # believing that would make the decider switch to the same window again.
    switched: tuple[Hashable, float] | None = None
    last_error_log = float("-inf")
    while True:
        if events is not None and events.poll() is not None:
            lists.invalidate()  # someone (maybe we) changed focus: re-read who is active
        msg = receiver.recv(timeout=_IDLE_TIMEOUT_S)
        receiving = _report_stream(msg, receiving)
        if msg is None or not decider.usable(msg):
            continue
        try:
            target = window_target(msg, lists, cfg)
        except Exception:
            if time.monotonic() - last_error_log >= _ERROR_LOG_EVERY_S:
                log.exception("reading the window list failed (not repeated for 10 s)")
                last_error_log = time.monotonic()
            continue
        active = lists.active_id()
        if switched is not None and (active == switched[0] or msg.t - switched[1] > cfg.settle_s):
            switched = None
        if switched is None and decider.set_current(active):  # also catches clicks
            log.debug("active window is now %s", decider.current)
        if target is not None:
            by_id[target.id] = target
        chosen = decider.feed(msg.t, target.id if target else None)
        if chosen is None:
            continue
        try:
            if switch_to_window(backend, by_id[chosen], msg):
                switched = (chosen, msg.t)
        except Exception:  # keep running if one backend call fails
            log.exception("focus switch to window %s failed", chosen)
        lists.invalidate()


def _report_stream(msg: GazeMessage | None, receiving: bool) -> bool:
    if msg is None and receiving:
        log.info("gaze stream stopped")
    elif msg is not None and not receiving:
        log.info("gaze stream started")
    return msg is not None


def main() -> None:
    setup_logging("app", "%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Move keyboard focus where the user looks.")
    parser.add_argument("--mode", choices=TARGET_MODES, help="overrides target.mode")
    args = parser.parse_args()
    config = load_config()
    mode = args.mode or config.target.mode
    receiver = GazeReceiver(config.udp.host, config.udp.port)  # fails fast if the port is taken
    backend = create_backend()
    # A plain `kill` should also restore the desktop (e.g. turn the dimming off again).
    sigterm_as_keyboard_interrupt()
    events = None
    try:
        if config.highlight.dim_inactive and not backend.start_highlight():
            log.info("highlight is not available with the %s backend", backend.name)
        screens, windows = backend.snapshot()
        events = backend.open_focus_events()
        if events is None:
            log.info("%s backend cannot report focus changes made outside OKOM", backend.name)
        if mode == "window":
            active = next((w for w in windows if w.active), None)
            decider = DwellDecider(config.decision, current=active.id if active else None)
            log.info(
                "mode window (dead zone %.0f px), focused at start: %r",
                config.target.dead_zone_px,
                active.title if active else None,
            )
            run_window_mode(backend, receiver, events, decider, config.target)
        else:
            decider = DwellDecider(config.decision, current=screen_of_active(screens, windows))
            log.info("mode screen, focused screen at start: %s", decider.current)
            screen_index = {s.name: s.index for s in screens}
            run_screen_mode(backend, receiver, events, decider, screen_index)
    except KeyboardInterrupt:
        pass
    finally:
        if events is not None:
            events.close()
        backend.stop_highlight()
        backend.close()
        receiver.close()


if __name__ == "__main__":
    main()
