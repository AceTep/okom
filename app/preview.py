"""Typing trigger hint: a frame around the window that typing would move focus to.

    python -m app.preview    # started by the launcher with "Switch when I start typing"

app.main (typing trigger) sends the target window's rectangle over UDP when it
changes, and nothing (null) when there is no target: the user looks at the
window that has focus, the gaze is not steady, or there is no face. This
process only draws: an orange frame around that rectangle, in a transparent
window that takes no clicks and no focus. On Linux it runs through X11
(XWayland under Wayland), as the gaze dot does, so the window manager never
manages it and app/ never sees it as a window to focus.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import sys
from dataclasses import dataclass

from app.backends.base import Rect
from shared.logs import setup_logging
from shared.overlay import qt_platform

log = logging.getLogger("app.preview")

RESEND_S = 1.0  # repeat the current state now and then, for a preview started late


def encode(rect: Rect | None) -> bytes:
    return json.dumps(None if rect is None else [rect.x, rect.y, rect.w, rect.h]).encode()


def decode(data: bytes) -> Rect | None:
    """The rectangle to frame, None for "nothing"; ValueError for anything else."""
    value = json.loads(data)
    if value is None:
        return None
    if (
        not isinstance(value, list)
        or len(value) != 4
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)
        or value[2] <= 0
        or value[3] <= 0
    ):
        raise ValueError(f"not a rectangle: {value!r}")
    return Rect(*value)


@dataclass
class PreviewSender:
    """app.main's side: sends the target rectangle when it changes (and every RESEND_S)."""

    host: str
    port: int
    _last: Rect | None = None
    _sent_at: float = float("-inf")

    def __post_init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def update(self, rect: Rect | None, now: float) -> bool:
        """True when something was sent."""
        if rect == self._last and now - self._sent_at < RESEND_S:
            return False
        self._last, self._sent_at = rect, now
        try:
            self._sock.sendto(encode(rect), (self.host, self.port))
        except OSError:
            pass  # no preview listening, or no network: the hint is optional
        return True

    def close(self) -> None:
        try:
            self._sock.sendto(encode(None), (self.host, self.port))  # leave no frame behind
        except OSError:
            pass
        self._sock.close()


def run(host: str, port: int, border_px: int) -> None:
    plugin = qt_platform(sys.platform, os.environ)
    if plugin:
        os.environ["QT_QPA_PLATFORM"] = plugin

    from PySide6.QtCore import QRect, Qt, QTimer
    from PySide6.QtGui import QColor, QPainter, QPen
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication.instance() or QApplication(sys.argv)
    flags = {"stop": False}

    class Frame(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle("okom typing preview")
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.WindowDoesNotAcceptFocus
                | Qt.WindowType.X11BypassWindowManagerHint
            )
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
            p = QPainter(self)
            p.setPen(QPen(QColor(232, 112, 50, 230), border_px))
            half = border_px // 2
            p.drawRect(self.rect().adjusted(half, half, -half - 1, -half - 1))
            p.end()

    frame = Frame()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    sock.setblocking(False)
    log.info("listening on udp://%s:%d", host, port)

    def tick() -> None:
        if flags["stop"]:
            app.quit()
            return
        rect, got = None, False
        while True:
            try:
                data = sock.recv(1024)
            except BlockingIOError:
                break
            try:
                rect, got = decode(data), True  # only the newest matters
            except ValueError as exc:
                log.debug("skipped a malformed message: %s", exc)
        if not got:
            return
        if rect is None:
            frame.hide()
        else:
            frame.setGeometry(QRect(rect.x, rect.y, rect.w, rect.h))
            frame.show()
            frame.update()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(16)

    # Signal handlers only set a flag; the timer quits Qt outside any painting.
    def request_stop(*_: object) -> None:
        flags["stop"] = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, request_stop)
    try:
        app.exec()
    finally:
        timer.stop()
        frame.close()
        sock.close()
        log.info("stopped")


def main() -> None:
    from app.config import load_config

    setup_logging("preview", "%(asctime)s %(message)s")
    cfg = load_config()
    if not cfg.typing.preview:
        log.info("typing.preview is off in app/config.yaml: nothing to show")
        return
    try:
        run(cfg.udp.host, cfg.typing.preview_port, cfg.typing.preview_border_px)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except OSError as exc:
        raise SystemExit(f"cannot listen on port {cfg.typing.preview_port}: {exc}") from None


if __name__ == "__main__":
    main()
