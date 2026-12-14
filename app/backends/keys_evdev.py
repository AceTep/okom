"""Linux keyboard gate for the typing trigger (python-evdev; Wayland and X11 alike).

The physical keyboards are grabbed, so only this program reads them, and every
event is passed on at once through a virtual keyboard (uinput) that the
compositor treats like any other. Before a key press is passed on, on_press()
may hold it for a moment (to move focus first). Only the moment of a press is
reported, never which key.

Safety:
- grab only when no key is held down, or the compositor would never see its
  release and the key would repeat forever (e.g. Enter that started the app);
- any error in the reading thread ungrabs the keyboards at once;
- if the process dies, the kernel ungrabs them with the closed file.

Needs read access to /dev/input/event* (group "input") and write access to
/dev/uinput (Fedora gives it to the logged-in user).
"""

from __future__ import annotations

import logging
import os
import selectors
import threading
import time
from collections.abc import Callable

from app.backends.base import KeyGate, KeyGateError

log = logging.getLogger(__name__)

VIRTUAL_NAME = "okom virtual keyboard"
_RELEASE_WAIT_S = 5.0  # give up if a key stays held this long at start
_SETTLE_S = 0.5  # let the compositor pick up the virtual keyboard before grabbing


def _evdev():
    try:
        import evdev
    except ImportError:
        raise KeyGateError("python-evdev is missing: uv pip install -r requirements.txt") from None
    return evdev


def is_keyboard(capabilities: dict, name: str, ecodes) -> bool:
    """A real typing keyboard: letters and space, not our own virtual one, and not a pointer.

    Some mice claim letter keys too (a Logitech MX Master 3 does, for its extra
    buttons). Grabbing one would route the pointer through this program, and if
    it hung the user would lose the mouse as well, the one way left to stop it."""
    keys = set(capabilities.get(ecodes.EV_KEY, []))
    pointer = ecodes.EV_REL in capabilities or ecodes.EV_ABS in capabilities
    pointer = pointer or bool(keys & {ecodes.BTN_LEFT, ecodes.BTN_TOUCH})
    letters = {ecodes.KEY_A, ecodes.KEY_Z, ecodes.KEY_SPACE} <= keys
    return name != VIRTUAL_NAME and letters and not pointer


class EvdevKeyGate(KeyGate):
    def __init__(self) -> None:
        self.failed: str | None = None  # set when the reading thread stopped on an error
        self._devices: list = []
        self._ui = None
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()
        self._grabbed = False

    def start(self, on_press: Callable[[float], None], on_repeat: Callable[[float], None]) -> None:
        evdev = _evdev()
        paths = [p for p in sorted(os.listdir("/dev/input")) if p.startswith("event")]
        readable = [f"/dev/input/{p}" for p in paths if os.access(f"/dev/input/{p}", os.R_OK)]
        if not readable:
            raise KeyGateError(
                "not allowed to read the keyboard: sudo usermod -aG input $USER, "
                "then log out and in again"
            )
        for path in readable:
            dev = evdev.InputDevice(path)
            if is_keyboard(dev.capabilities(), dev.name, evdev.ecodes):
                self._devices.append(dev)
            else:
                dev.close()
        if not self._devices:
            raise KeyGateError("no keyboard found among the readable input devices")
        try:
            self._ui = evdev.UInput.from_device(*self._devices, name=VIRTUAL_NAME)
        except (OSError, evdev.UInputError) as exc:
            self.close()
            raise KeyGateError(f"cannot create a virtual keyboard (/dev/uinput): {exc}") from None
        time.sleep(_SETTLE_S)
        self._wait_for_released_keys()
        for dev in self._devices:
            dev.grab()
        self._grabbed = True
        log.info("keyboard gate on: %s", ", ".join(d.name for d in self._devices))
        self._thread = threading.Thread(
            target=self._run, args=(on_press, on_repeat, evdev.ecodes), name="key-gate", daemon=True
        )
        self._thread.start()

    def _wait_for_released_keys(self) -> None:
        deadline = time.monotonic() + _RELEASE_WAIT_S
        while any(dev.active_keys() for dev in self._devices):
            if time.monotonic() > deadline:
                self.close()
                raise KeyGateError("a key stays pressed; release all keys and start again")
            time.sleep(0.02)

    def _run(
        self,
        on_press: Callable[[float], None],
        on_repeat: Callable[[float], None],
        ecodes,
    ) -> None:
        sel = selectors.DefaultSelector()
        for dev in self._devices:
            sel.register(dev, selectors.EVENT_READ)
        try:
            while not self._stopping.is_set():
                for key, _ in sel.select(timeout=0.2):
                    for ev in key.fileobj.read():
                        if ev.type == ecodes.EV_KEY and ev.value == 1:
                            on_press(ev.timestamp())  # may hold this press for a moment
                        elif ev.type == ecodes.EV_KEY and ev.value == 2:
                            on_repeat(ev.timestamp())  # autorepeat: forwarded unchanged below
                        self._ui.write_event(ev)
        except Exception as exc:  # never keep a keyboard grabbed after an error
            if not self._stopping.is_set():
                self.failed = str(exc) or type(exc).__name__
                log.exception("keyboard gate stopped, keyboard released")
                self._release()
        finally:
            sel.close()

    def _release(self) -> None:
        if self._grabbed:
            for dev in self._devices:
                try:
                    dev.ungrab()
                except OSError:
                    pass
            self._grabbed = False

    def close(self) -> None:
        self._stopping.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._release()
        for dev in self._devices:
            dev.close()
        self._devices = []
        if self._ui is not None:
            self._ui.close()
            self._ui = None
