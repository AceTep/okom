"""What the launcher runs and shows, without any Qt (unit-tested)."""

from __future__ import annotations

import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from eval.task import STUDY_DIR
from gaze.selection import CALIBRATION_DIR, choose, read_recordings

REPO_ROOT = Path(__file__).resolve().parent.parent
MODEL_FILE = REPO_ROOT / "models" / "face_landmarker.task"
CONDITION_RE = re.compile(r"[a-z0-9_-]{1,32}")
# Offered in the launcher; any other label can still be typed (e.g. "classroom").
PRESET_CONDITIONS = ("normal", "glasses", "dim", "bright", "posture")


@dataclass(frozen=True, slots=True)
class Command:
    label: str  # shown in the log, e.g. "gaze"
    program: str
    args: list[str]


def python_module(label: str, module: str, *args: str, share_camera: bool = False) -> Command:
    """`python -m module args`, optionally through pw-v4l2 so OBS can use the camera too."""
    base = [sys.executable, "-m", module, *args]
    if share_camera:
        return Command(label, "pw-v4l2", base)
    return Command(label, base[0], base[1:])


def calibrate_command(condition: str, share_camera: bool, quick: bool = False) -> Command:
    """Full calibration, or with quick=True five points per screen to correct the current one."""
    args = ["--condition", condition, *(["--quick"] if quick else [])]
    return python_module("calibration", "gaze.calibration", *args, share_camera=share_camera)


DOT, PREVIEW = "monitor", "preview"
OPTIONAL = frozenset({DOT, PREVIEW})  # helpers that may stop without stopping the others


def start_commands(
    recording: Path,
    share_camera: bool,
    gaze_dot: bool = False,
    mode: str | None = None,
    trigger: str | None = None,
    smooth_dot: bool = False,
) -> list[Command]:
    """The exact recording shown in the launcher is the one gaze.main trains on.

    mode ("screen" or "window") and trigger ("dwell" or "typing") override
    target.mode and target.trigger in app/config.yaml. smooth_dot only changes how the
    gaze dot is drawn, never what app/ gets."""
    app_args = [*(["--mode", mode] if mode else []), *(["--trigger", trigger] if trigger else [])]
    commands = [
        python_module("app", "app.main", *app_args),
        python_module(
            "gaze", "gaze.main", "--recording", str(recording), share_camera=share_camera
        ),
    ]
    if gaze_dot:
        commands.append(
            python_module(DOT, "gaze.monitor", "--smooth" if smooth_dot else "--no-smooth")
        )
    if trigger == "typing":
        commands.append(python_module(PREVIEW, "app.preview"))  # the frame where typing goes
    return commands


def can_share_camera() -> bool:
    return sys.platform.startswith("linux") and shutil.which("pw-v4l2") is not None


@dataclass(frozen=True, slots=True)
class CalibrationInfo:
    path: Path
    condition: str
    started: float  # Unix time
    samples_with_face: int
    screens: list[str]
    quality: dict | None  # gaze.models.Quality.as_dict(), None for old recordings
    only_weak: bool = False  # chosen although weak: nothing better for this condition
    skipped: tuple[tuple[float, str], ...] = ()  # newer recordings not used: (started, verdict)
    quick_started: float | None = None  # Unix time of the quick recalibration used with it

    @property
    def usable(self) -> bool:
        return self.quality is None or self.quality.get("verdict") != "unusable"


def _use_quick() -> bool:
    from gaze.config import load_config

    try:
        return load_config().calibration.use_quick
    except (OSError, ValueError, TypeError):  # gaze.main reports a broken config on Start
        return True


def _unix(started: str) -> float:
    return time.mktime(time.strptime(started, "%Y-%m-%dT%H:%M:%S"))


def chosen_calibration(
    condition: str, data_dir: Path = CALIBRATION_DIR, use_quick: bool | None = None
) -> CalibrationInfo | None:
    """The calibration Start will use (rule in gaze/selection.py), or None.

    use_quick: calibration.use_quick from gaze/config.yaml (read when None); when
    off, gaze.main ignores quick recordings, so they are not reported either."""
    if use_quick is None:
        use_quick = _use_quick()
    choice = choose(read_recordings(data_dir), condition)
    if choice is None:
        return None
    r = choice.recording
    try:
        return CalibrationInfo(
            path=r.path,
            condition=r.condition,
            started=_unix(r.started),
            samples_with_face=int(r.meta["samples_with_face"]),
            screens=r.screens,
            quality=r.meta.get("quality"),
            only_weak=choice.weak,
            skipped=tuple((_unix(x.started), x.verdict or "?") for x in choice.skipped),
            quick_started=_unix(choice.quick.started) if choice.quick and use_quick else None,
        )
    except (KeyError, ValueError):
        return None


def any_calibration(condition: str, data_dir: Path = CALIBRATION_DIR) -> bool:
    """A full calibration exists for the condition (a quick one alone is not a calibration)."""
    return any(r.condition == condition and not r.quick for r in read_recordings(data_dir))


def describe_age(started: float, now: float | None = None) -> str:
    now = time.time() if now is None else now
    if time.strftime("%Y-%m-%d", time.localtime(started)) == time.strftime(
        "%Y-%m-%d", time.localtime(now)
    ):
        return time.strftime("today %H:%M", time.localtime(started))
    days = max(1, round((now - started) / 86400))
    when = time.strftime("%d.%m. %H:%M", time.localtime(started))
    return f"{when} ({days} day{'s' if days != 1 else ''} ago)"


QUALITY_COLOR = {"good": "#2a2", "weak": "#c80", "unusable": "#d33"}


def describe_quality(quality: dict | None) -> tuple[str, str]:
    """(short text, colour) for the calibration status line."""
    if quality is None:
        return "quality not measured", ""
    verdict = quality.get("verdict", "?")
    accuracy = quality.get("accuracy")
    short = f"quality {100 * accuracy:.1f} %" if accuracy is not None else "unusable"
    return short, QUALITY_COLOR.get(verdict, "")


def known_conditions(data_dir: Path = CALIBRATION_DIR) -> list[str]:
    """Presets first, then every other condition that already has a recording."""
    recorded = set()
    if data_dir.exists():
        for path in data_dir.iterdir():
            _, _, condition = path.name.partition("_")
            if CONDITION_RE.fullmatch(condition) and (path / "meta.json").exists():
                recorded.add(condition)
    return list(PRESET_CONDITIONS) + sorted(recorded - set(PRESET_CONDITIONS))


# ---- user study (docs/korisnicki-test/protokol.md) ------------------------

TASK = "task"
PARTICIPANT_RE = re.compile(r"[A-Za-z]{1,4}[0-9]{1,4}")
# The six orders of the three conditions, A = mouse, B = dwell, C = typing:
# participant 1 gets the first, 2 the second, ..., 7 the first again.
_ORDERS = ("ABC", "ACB", "BAC", "BCA", "CAB", "CBA")
_LETTERS = {"A": "mouse", "B": "dwell", "C": "typing"}


def study_order(participant: str) -> list[str]:
    """Conditions in the order the protocol gives this participant (by the number in the code)."""
    number = int(re.sub(r"\D", "", participant) or "1")
    return [_LETTERS[c] for c in _ORDERS[(number - 1) % len(_ORDERS)]]


def done_conditions(participant: str, study_dir: Path = STUDY_DIR) -> set[str]:
    """Conditions with a saved result for this participant."""
    return {p.stem.split("_")[1] for p in study_dir.glob(f"{participant}_*_*.csv")}


def next_condition(participant: str, study_dir: Path = STUDY_DIR) -> str | None:
    """The first condition of the participant's order without a result yet; None when all done."""
    done = done_conditions(participant, study_dir)
    return next((c for c in study_order(participant) if c not in done), None)


def calibration_condition(participant: str) -> str:
    """The calibration label for a participant: their code in lower case (P01 -> p01)."""
    return participant.lower()


def study_commands(
    participant: str,
    condition: str,
    layout: str,
    recording: Path | None,
    share_camera: bool = False,
) -> list[Command]:
    """Everything one condition needs, the task last.

    mouse: the task alone (OKOM off). dwell / typing: OKOM in window mode with
    that trigger, trained on the participant's calibration, then the task."""
    task = python_module(
        TASK,
        "eval.task",
        "--participant",
        participant,
        "--condition",
        condition,
        "--layout",
        layout,
    )
    if condition == "mouse":
        return [task]
    if recording is None:
        raise ValueError(f"{condition} needs the participant's calibration")
    trigger = "typing" if condition == "typing" else "dwell"
    return [*start_commands(recording, share_camera, mode="window", trigger=trigger), task]
