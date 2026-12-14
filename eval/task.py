"""User study task: type alternately in two windows, measured per trial.

    python -m eval.task --participant P01 --condition mouse
    python -m eval.task --participant P01 --condition dwell --layout screens

Two windows, "left" and "right" (side by side on one screen, or one per
screen). Each trial names a short word and the window to type it in; the
participant moves focus there with the method under test (mouse click, gaze
with dwell, gaze with typing) and types the word. A quarter of the trials keep
the same window, so that any focus change during them is clearly unwanted.

Measured per trial, from the moment the word appears:
- focus_s: until the target window has focus
- first_char_s: until the first correct letter arrives in the target window
- done_s: until the word is complete
- wrong_window_chars: letters that went to the other window (focus errors)
- typos: wrong letters in the target window (typing errors, not focus errors)
- unwanted_switches: focus moving to the non-target window during the trial
- prefocused: a switch trial whose target already had focus when the word
  appeared (moved there during the pause); its focus_s says nothing

Focus changes between a finished word and the next one belong to no trial.

Only these numbers are saved, to data/study/<participant>_<condition>_<time>.csv,
under the participant's code: no names, no images, no typed text.
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import random
import signal
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from shared.logs import setup_logging

log = logging.getLogger("eval.task")

STUDY_DIR = Path(__file__).resolve().parent.parent / "data" / "study"
CONDITIONS = ("mouse", "dwell", "typing")
WINDOWS = ("left", "right")
# Short, common words in plain ASCII, so no keyboard layout gets in the way.
WORDS = tuple(
    "kuca more rijeka grad polje jabuka stol prozor knjiga vrata sunce oblak brod most cesta "
    "park trava cvijet vjetar zima ljeto jesen kamen pijesak otok luka selo lampa olovka papir "
    "torba sat kava caj mlijeko kruh sir".split()
)


@dataclass(frozen=True, slots=True)
class Trial:
    number: int  # 1-based, practice trials included
    target: str  # "left" | "right"
    word: str
    stay: bool  # same window as the previous trial
    practice: bool


def make_trials(n: int, practice: int, seed: int, stay_fraction: float = 0.25) -> list[Trial]:
    """practice + n trials: windows mostly alternate, some stay; no word twice in a row."""
    rng = random.Random(seed)
    words = list(WORDS)
    trials: list[Trial] = []
    target = rng.choice(WINDOWS)
    previous_word = ""
    for i in range(practice + n):
        stay = i > 0 and rng.random() < stay_fraction
        if i > 0 and not stay:
            target = "right" if target == "left" else "left"
        word = rng.choice([w for w in words if w != previous_word])
        previous_word = word
        trials.append(Trial(i + 1, target, word, stay, i < practice))
    return trials


@dataclass
class TrialResult:
    number: int
    practice: bool
    target: str
    stay: bool
    word: str
    focus_s: float | None = None
    first_char_s: float | None = None
    done_s: float | None = None
    wrong_window_chars: int = 0
    typos: int = 0
    unwanted_switches: int = 0
    prefocused: bool = False


@dataclass
class TaskSession:
    """The task's logic, fed with timestamped events; the windows only display it."""

    trials: list[Trial]
    focused: str | None = None
    results: list[TrialResult] = field(default_factory=list)
    _index: int = -1
    _shown_at: float = 0.0
    _typed: int = 0
    _wrong: str = ""  # wrong letters after the correct ones, to be deleted with Backspace
    _started_at: float | None = None
    _ended_at: float | None = None

    @property
    def current(self) -> Trial | None:
        return self.trials[self._index] if 0 <= self._index < len(self.trials) else None

    @property
    def typed(self) -> int:
        """Letters of the current word typed correctly so far."""
        return self._typed

    @property
    def wrong(self) -> str:
        """Wrong letters typed after them, shown in red until deleted."""
        return self._wrong

    def peek_next(self) -> Trial | None:
        return self.trials[self._index + 1] if self._index + 1 < len(self.trials) else None

    @property
    def finished(self) -> bool:
        return self._index >= len(self.trials)

    def next_trial(self, t: float) -> Trial | None:
        """Show the next word at time t; None when all trials are done."""
        self._index += 1
        trial = self.current
        if trial is None:
            self._ended_at = t
            return None
        if self._started_at is None and not trial.practice:
            self._started_at = t
        self._shown_at, self._typed, self._wrong = t, 0, ""
        r = TrialResult(trial.number, trial.practice, trial.target, trial.stay, trial.word)
        if self.focused == trial.target:
            r.focus_s = 0.0  # already there: a stay trial, or moved early (prefocused)
            r.prefocused = not trial.stay
        self.results.append(r)
        return trial

    def on_focus(self, t: float, window: str) -> None:
        if window == self.focused:
            return
        self.focused = window
        trial, r = self.current, self._result()
        if trial is None or r is None or r.done_s is not None:
            return  # between a finished word and the next one: no target, nothing to count
        if window == trial.target:
            if r.focus_s is None:
                r.focus_s = t - self._shown_at
        else:
            r.unwanted_switches += 1

    def on_char(self, t: float, window: str, char: str) -> bool:
        """A typed letter; True when it completed the word."""
        trial, r = self.current, self._result()
        if trial is None or r is None or len(char) != 1 or not char.isprintable() or char.isspace():
            return False  # Backspace, Enter, arrows, modifiers: not letters
        if self._typed >= len(trial.word):
            return False  # the word is done; letters before the next one count for nothing
        if window != trial.target:
            r.wrong_window_chars += 1
            return False
        if self._wrong or char.lower() != trial.word[self._typed]:
            self._wrong += char  # red until deleted: nothing correct counts after a mistake
            r.typos += 1
            return False
        if r.first_char_s is None:
            r.first_char_s = t - self._shown_at
        self._typed += 1
        if self._typed == len(trial.word):
            r.done_s = t - self._shown_at
            return True
        return False

    def on_backspace(self, window: str) -> None:
        """Delete the last red letter, else the last green one (in the target window only)."""
        trial = self.current
        if trial is None or window != trial.target or self._typed >= len(trial.word):
            return
        if self._wrong:
            self._wrong = self._wrong[:-1]
        elif self._typed:
            self._typed -= 1

    def _result(self) -> TrialResult | None:
        return self.results[-1] if self.results and self.current is not None else None

    def summary(self) -> dict:
        """Measured trials only (no practice): the numbers a report needs."""
        rows = [r for r in self.results if not r.practice and r.done_s is not None]
        minutes = (
            (self._ended_at - self._started_at) / 60
            if self._started_at is not None and self._ended_at is not None
            else None
        )
        unwanted = sum(r.unwanted_switches for r in rows)
        return {
            "trials": len(rows),
            "minutes": minutes,
            "unwanted_per_min": unwanted / minutes if minutes else None,
            "wrong_window_chars": sum(r.wrong_window_chars for r in rows),
        }


def save(session: TaskSession, participant: str, condition: str, out_dir: Path = STUDY_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{participant}_{condition}_{time.strftime('%Y%m%d-%H%M%S')}.csv"
    fields = list(asdict(session.results[0])) if session.results else []
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for r in session.results:
            writer.writerow(asdict(r))
    return path


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="User study task: type in two windows.")
    parser.add_argument("--participant", required=True, help="code such as P01, never a name")
    parser.add_argument("--condition", required=True, choices=CONDITIONS)
    parser.add_argument("--trials", type=int, default=20, help="measured trials")
    parser.add_argument("--practice", type=int, default=3, help="practice trials first")
    parser.add_argument(
        "--layout",
        choices=("side", "screens"),
        default="side",
        help="side: both windows on one screen; screens: one window per screen",
    )
    parser.add_argument("--screen", type=int, default=0, help="layout side: which screen")
    parser.add_argument("--seed", type=int, default=None, help="trial order (default: random)")
    args = parser.parse_args(argv)
    if not args.participant.replace("_", "").isalnum() or len(args.participant) > 16:
        parser.error("participant: a short code such as P01 (letters and digits)")
    return args


PAUSE_S = 0.5  # between a finished word and the next one
GREEN, RED = "#2a9d3c", "#d33"
COUNTDOWN_S = 3


def run(args: argparse.Namespace) -> Path | None:
    """Show the two windows, run the trials, save the results; None if aborted at once."""
    from gaze.monitor import qt_platform

    plugin = qt_platform(sys.platform, os.environ) if os.environ.get("DISPLAY") else None
    if plugin:  # X11 (XWayland under Wayland) lets the task place its windows
        os.environ["QT_QPA_PLATFORM"] = plugin

    from PySide6.QtCore import QEvent, Qt, QTimer
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

    from gaze.overlay import ordered_qt_screens

    app = QApplication.instance() or QApplication(sys.argv)
    session = TaskSession(make_trials(args.trials, args.practice, args.seed))
    flags = {"stop": False}

    class TaskWindow(QWidget):
        def __init__(self, name: str) -> None:
            super().__init__()
            self.name = name
            self.setWindowTitle(f"OKOM study – {name}")
            self.big = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            self.big.setTextFormat(Qt.TextFormat.RichText)
            self.big.setFont(QFont("Sans", 40, QFont.Weight.Bold))
            self.small = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            self.small.setFont(QFont("Sans", 16))
            layout = QVBoxLayout(self)
            layout.addStretch()
            layout.addWidget(self.big)
            layout.addWidget(self.small)
            layout.addStretch()

        def changeEvent(self, event) -> None:  # noqa: N802 - Qt API
            if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
                session.on_focus(time.time(), self.name)
                show()
            super().changeEvent(event)

        def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
            if event.key() == Qt.Key.Key_Escape:
                flags["stop"] = True
                return
            if event.key() == Qt.Key.Key_Backspace:
                session.on_backspace(self.name)
                show()
                return
            if session.current is not None and session.on_char(
                time.time(), self.name, event.text()
            ):
                show()
                QTimer.singleShot(int(PAUSE_S * 1000), advance)
            else:
                show()

    windows = {name: TaskWindow(name) for name in WINDOWS}
    screens = ordered_qt_screens()
    if args.layout == "screens" and len(screens) >= 2:
        for name, screen in zip(WINDOWS, screens[:2], strict=True):
            windows[name].setGeometry(screen.availableGeometry().adjusted(40, 40, -40, -40))
    else:
        g = screens[min(args.screen, len(screens) - 1)].availableGeometry()
        half = g.width() // 2
        windows["left"].setGeometry(g.x() + 20, g.y() + 40, half - 40, g.height() - 80)
        windows["right"].setGeometry(g.x() + half + 20, g.y() + 40, half - 40, g.height() - 80)
    for w in windows.values():
        w.show()

    def coloured(word: str, typed: int, wrong: str) -> str:
        """Green: typed right; red: typed wrong (delete it); plain: still to type."""
        return (
            f"<span style='color:{GREEN}'>{word[:typed]}</span>"
            f"<span style='color:{RED}'>{wrong}</span>"
            f"<span>{word[typed + len(wrong) :]}</span>"
        )

    def show() -> None:
        trial = session.current
        for name, w in windows.items():
            if trial is None:
                w.big.setText("Thank you!" if session.finished else "")
                w.small.setText("")
            elif name == trial.target:
                done = session.typed == len(trial.word)
                w.big.setText(
                    "\u2713" if done else coloured(trial.word, session.typed, session.wrong)
                )
                hint = "delete the red letter (Backspace)" if session.wrong else "type it here"
                w.small.setText(
                    ("PRACTICE \u2013 does not count \u00b7 " if trial.practice else "") + hint
                )
            else:
                arrow = "\u2192 RIGHT" if trial.target == "right" else "\u2190 LEFT"
                w.big.setText(arrow)
                w.small.setText(f"type in the {trial.target.upper()} window")

    def message(big: str, small: str) -> None:
        for w in windows.values():
            w.big.setText(big)
            w.small.setText(small)

    def countdown(seconds: int, small: str, then) -> None:
        """Both windows count down from `seconds`, then call `then`."""
        if seconds == 0:
            then()
            return
        message(str(seconds), small)
        QTimer.singleShot(1000, lambda: countdown(seconds - 1, small, then))

    def advance() -> None:
        before, upcoming = session.current, session.peek_next()
        if (
            before is not None
            and before.practice
            and upcoming is not None
            and not upcoming.practice
        ):
            # a clear break: the participant must know the real test starts now
            real = sum(not t.practice for t in session.trials)
            message("Practice done", f"now comes the real test: {real} words")
            QTimer.singleShot(
                2000, lambda: countdown(COUNTDOWN_S, "real test: get ready", next_word)
            )
            return
        next_word()

    def next_word() -> None:
        if session.next_trial(time.time()) is None:
            show()
            QTimer.singleShot(1500, app.quit)
        show()

    practice = sum(t.practice for t in session.trials)
    first = f"{practice} practice words first, they do not count" if practice else "get ready"
    countdown(COUNTDOWN_S, f"{args.condition}: {first}", next_word)

    # Signal handlers only set a flag; a timer quits Qt outside painting (see docs/dnevnik.md).
    def request_stop(*_: object) -> None:
        flags["stop"] = True

    stopper = QTimer()
    stopper.timeout.connect(lambda: app.quit() if flags["stop"] else None)
    stopper.start(100)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, request_stop)
    app.exec()
    stopper.stop()
    for w in windows.values():
        w.close()
    if not session.results:
        log.info("stopped before the first trial, nothing saved")
        return None
    path = save(session, args.participant, args.condition)
    s = session.summary()
    per_min = "-" if s["unwanted_per_min"] is None else f"{s['unwanted_per_min']:.2f}"
    early = "" if session.finished else " (stopped early)"
    log.info("saved %s: %d measured trials%s", path, s["trials"], early)
    log.info(
        "unwanted switches per minute %s, letters in the wrong window %d",
        per_min,
        s["wrong_window_chars"],
    )
    return path


def main() -> None:
    setup_logging("task", "%(asctime)s %(message)s")
    run(parse_args())


if __name__ == "__main__":
    main()
