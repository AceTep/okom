"""Gaze dot: shows on the screens where the gaze engine thinks the user looks.

    python -m gaze.monitor          # while gaze.main runs
    python -m gaze.monitor --csv    # also save every message to data/gaze/<time>.csv

A separate process that only listens: gaze.main sends a copy of every message
to udp.monitor_port, so the dot can crash or be closed without touching the
engine or app/. One transparent window per screen lets clicks and typing pass
through and never takes focus. On Linux it always runs through X11 (XWayland
under Wayland): there the window manager leaves the window alone
(override-redirect), so it stays on top, is not dimmed and is never a focus
target for app/. A Wayland window could be all of that, so without X11 the dot
refuses to start rather than risk taking the focus.

With --smooth (display only, nothing else sees it) the dot is the mean of the
last few points (monitor.smoothing) and glides between them; --csv still
saves the raw messages.

Orange dot: confident screen and point. Grey ring: unsure, at the last
confident place. Nothing: no face, or no message for a while.
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import signal
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from gaze.config import MonitorConfig, load_config
from gaze.smoothing import DisplayEase, PointSmoother, make_point_smoother
from shared.logs import setup_logging
from shared.overlay import qt_platform
from shared.protocol import GazeMessage, ProtocolError

log = logging.getLogger("gaze.monitor")

GAZE_DIR = Path(__file__).resolve().parent.parent / "data" / "gaze"


@dataclass(frozen=True, slots=True)
class Dot:
    screen: int
    x: float  # 0..1 within the screen
    y: float
    sure: bool


class DotState:
    """Which dot to draw, from the stream of messages (pure logic, tested)."""

    def __init__(self, stale_s: float, smoother: PointSmoother | None = None) -> None:
        self.stale_s = stale_s
        self._smoother = smoother
        self._last: GazeMessage | None = None
        self._received = 0.0
        self._confident: Dot | None = None

    def update(self, msg: GazeMessage, received: float) -> None:
        self._last, self._received = msg, received
        if not msg.face:
            self._reset_smoother()
        elif msg.screen is not None:
            x, y = msg.x, msg.y
            if self._smoother is not None:
                x, y = self._smoother(msg.t, msg.screen, x, y)
            self._confident = Dot(msg.screen, x, y, True)

    def _reset_smoother(self) -> None:
        if self._smoother is not None:
            self._smoother.reset()

    def current(self, now: float) -> Dot | None:
        msg = self._last
        if msg is None or now - self._received > self.stale_s:
            self._reset_smoother()  # the next confident point starts fresh
            return None
        if not msg.face:
            return None
        if msg.screen is not None:
            return self._confident
        if self._confident is None:
            return None
        c = self._confident
        return Dot(c.screen, c.x, c.y, False)


def shown_dot(state: DotState, ease: DisplayEase | None, now: float) -> Dot | None:
    """The dot to draw this frame: the state's dot, glided by `ease` when there is one."""
    dot = state.current(now)
    if ease is None:
        return dot
    if dot is None:
        ease.reset()
        return None
    ease.set_target(dot.screen, dot.x, dot.y)
    shown = ease.step(now)
    if shown is None:
        return dot
    return Dot(shown[0], shown[1], shown[2], dot.sure)


class CsvLog:
    """Every message with its arrival time, for later accuracy measurements."""

    FIELDS = ("received", "t", "face", "users", "screen", "x", "y", "conf", "blink")

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        # line buffered: every row reaches the disk even if the dot is killed
        self._file = path.open("w", newline="", buffering=1)
        self._writer = csv.writer(self._file)
        self._writer.writerow(self.FIELDS)

    def write(self, msg: GazeMessage, received: float) -> None:
        self._writer.writerow(
            (
                f"{received:.3f}",
                f"{msg.t:.3f}",
                int(msg.face),
                msg.users,
                "" if msg.screen is None else msg.screen,
                f"{msg.x:.4f}",
                f"{msg.y:.4f}",
                f"{msg.conf:.3f}",
                int(msg.blink),
            )
        )

    def close(self) -> None:
        self._file.close()


def open_socket(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    sock.setblocking(False)
    return sock


def read_messages(sock: socket.socket) -> list[GazeMessage]:
    """Everything waiting in the socket; malformed packets are skipped."""
    out = []
    while True:
        try:
            data = sock.recv(65536)
        except BlockingIOError:
            return out
        try:
            out.append(GazeMessage.from_json(data))
        except ProtocolError as exc:
            log.debug("skipped a malformed message: %s", exc)


def run(
    port: int, host: str, cfg: MonitorConfig, csv_path: Path | None, smooth: bool = False
) -> None:
    # Before Qt starts: X11 keeps an override-redirect window on top and out of
    # the window manager's lists; Wayland has no such window.
    plugin = qt_platform(sys.platform, os.environ)
    if plugin:
        os.environ["QT_QPA_PLATFORM"] = plugin

    from PySide6.QtCore import QPointF, Qt, QTimer
    from PySide6.QtGui import QColor, QPainter, QPen
    from PySide6.QtWidgets import QApplication, QWidget

    from gaze.overlay import ordered_qt_screens

    app = QApplication.instance() or QApplication(sys.argv)
    sm = cfg.smoothing
    state = DotState(cfg.stale_s, make_point_smoother(sm) if smooth else None)
    ease = DisplayEase(sm.ease_s) if smooth else None
    if smooth:
        detail = {"mean": f"n={sm.mean_n}", "one_euro": f"cutoff={sm.min_cutoff_hz} Hz"}
        log.info("smoothing: %s %s, ease %.2f s", sm.kind, detail.get(sm.kind, ""), sm.ease_s)
    radius = cfg.dot_radius_px
    flags = {"stop": False}

    class DotWindow(QWidget):
        def __init__(self, index: int) -> None:
            super().__init__()
            self.index = index
            self.dot: Dot | None = None
            self.setWindowTitle(f"okom gaze dot {index}")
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

        def show_dot(self, dot: Dot | None) -> None:
            mine = dot if dot is not None and dot.screen == self.index else None
            if mine != self.dot:
                self.dot = mine
                self.update()

        def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
            if self.dot is None:
                return
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            centre = QPointF(self.dot.x * self.width(), self.dot.y * self.height())
            if self.dot.sure:
                p.setPen(QPen(QColor(255, 255, 255, 230), 2))
                p.setBrush(QColor(232, 112, 50, 200))
            else:
                p.setPen(QPen(QColor(150, 150, 150, 220), 3))
                p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(centre, radius, radius)
            p.end()

    windows = []
    for i, screen in enumerate(ordered_qt_screens()):
        w = DotWindow(i)
        w.setScreen(screen)
        w.setGeometry(screen.geometry())
        w.show()
        windows.append(w)
        log.info("screen %d = %s at %s", i, screen.name(), screen.geometry().getRect())

    sock = open_socket(host, port)
    csv_log = CsvLog(csv_path) if csv_path else None
    if csv_log:
        log.info("saving messages to %s", csv_log.path)
    log.info("listening on udp://%s:%d", host, port)

    def tick() -> None:
        if flags["stop"]:
            app.quit()
            return
        now = time.time()
        for msg in read_messages(sock):
            state.update(msg, now)
            if csv_log:
                csv_log.write(msg, now)
        dot = shown_dot(state, ease, now)
        for w in windows:
            w.show_dot(dot)

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(16)

    # Signal handlers only set a flag; the timer quits Qt outside any painting
    # (quitting from inside paintEvent crashed Qt on Wayland, see docs/dnevnik.md).
    def request_stop(*_: object) -> None:
        flags["stop"] = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, request_stop)
    try:
        app.exec()
    finally:
        timer.stop()
        for w in windows:
            w.close()
        sock.close()
        if csv_log:
            csv_log.close()
        log.info("stopped")


def main() -> None:
    setup_logging("monitor", "%(asctime)s %(message)s")
    parser = argparse.ArgumentParser(description="Show the gaze point as a dot on the screens.")
    parser.add_argument(
        "--csv", action="store_true", help="also save every message to data/gaze/<time>.csv"
    )
    parser.add_argument(
        "--smooth",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="smooth the dot or not (display only); default: monitor.smoothing.enabled",
    )
    args = parser.parse_args()
    cfg = load_config()
    udp = cfg.udp
    path = GAZE_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}.csv" if args.csv else None
    try:
        run(
            udp.monitor_port,
            udp.host,
            cfg.monitor,
            path,
            cfg.monitor.smoothing.enabled if args.smooth is None else args.smooth,
        )
    except (RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    except OSError as exc:
        raise SystemExit(f"cannot listen on udp://{udp.host}:{udp.monitor_port}: {exc}") from None


if __name__ == "__main__":
    main()
