"""Gaze engine: camera -> face -> features -> screen -> UDP message to app/.

    python -m gaze.main                       # model from the newest calibration
    python -m gaze.main --condition normal    # newest calibration with that condition
    python -m gaze.main --recording DIR       # model from a chosen calibration

The models are trained at start-up from a saved calibration (a fraction of a
second), so there is no separate model file that could get out of date: one
for the screen, and one per screen for the point within it (x, y). With
point.enabled off, x and y are sent as the screen centre.
"""

from __future__ import annotations

import argparse
import logging
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from gaze.calibration import Recording, load
from gaze.camera import Camera
from gaze.config import GazeConfig, load_config
from gaze.features import FEATURE_NAMES, extract, face_size, is_blinking
from gaze.identity import (
    NOSE_TIP,
    FaceEmbedder,
    Selection,
    UserSelector,
    load_face_print,
    person_changed,
)
from gaze.landmarks import LandmarkDetector
from gaze.models import PointPredictor, ScreenPredictor, train_point_predictor, train_predictor
from gaze.selection import choose, quick_for, read_recordings
from gaze.sender import GazeSender
from gaze.smoothing import OneEuroFilter
from shared.logs import setup_logging
from shared.protocol import GazeMessage
from shared.signals import sigterm_as_keyboard_interrupt

log = logging.getLogger("gaze.main")

_STATUS_EVERY_S = 2.0
_LIDS = [FEATURE_NAMES.index(n) for n in ("blink_right", "blink_left")]


def smooth_features(smooth: OneEuroFilter, t: float, raw: np.ndarray) -> np.ndarray:
    """Smoothed feature vector, except the eyelids, which stay raw.

    Smoothed lids stay "closed" for ~100 ms after a blink while the frame is no
    longer flagged as one, and the point model (trained on raw lids, blinks left
    out) then jumps towards the bottom of the screen."""
    out = smooth(t, raw)
    out[_LIDS] = raw[_LIDS]
    return out


def build_message(
    t: float,
    users: int,
    vector,
    blink: bool,
    predictor: ScreenPredictor,
    unsure_below: float,
    point: PointPredictor | None = None,
    paused: bool = False,
) -> GazeMessage:
    """Protocol message for one frame. vector is None when no face was found.

    x, y stay at the centre when there is no point model or no confident screen.
    paused (unclear whose face it is): a face is there, but no screen, x, y or
    confidence, so app/ neither switches nor counts it towards a dwell."""
    if vector is not None and paused:
        return GazeMessage(
            t=t, face=True, users=users, screen=None, x=0.5, y=0.5, conf=0.0, blink=blink
        )
    if vector is None:
        return GazeMessage(
            t=t, face=False, users=users, screen=None, x=0.5, y=0.5, conf=0.0, blink=False
        )
    screen, conf = predictor.predict(vector)
    sure = conf >= unsure_below
    x, y = point.predict(vector, screen) if point is not None and sure else (0.5, 0.5)
    return GazeMessage(
        t=t,
        face=True,
        users=users,
        screen=screen if sure else None,
        x=x,
        y=y,
        conf=conf,
        blink=blink,
    )


@dataclass
class UserPause:
    """Paused while it is unclear whose face is the user's, and hold_s after.

    Unclear = two faces about equally close and the calibrated user not
    recognised. The hold keeps one frame in which MediaPipe misses the second
    face from letting a stranger's gaze through."""

    hold_s: float
    paused: bool = False
    _until: float = float("-inf")

    def update(self, t: float, unclear: bool) -> bool:
        if unclear:
            self._until = t + self.hold_s
        paused = unclear or t < self._until
        if paused != self.paused:
            self.paused = paused
            if paused:
                log.info("unclear whose face is the user's: gaze paused until one user is clear")
            else:
                log.info("one user again: gaze resumed")
        return paused


def choose_recording(condition: str | None) -> Path:
    """Newest good calibration (see gaze/selection.py), with a clear message if none."""
    recordings = read_recordings()
    choice = choose(recordings, condition)
    which = f"with condition {condition!r} " if condition else ""
    if choice is None:
        if any(condition in (None, r.condition) and not r.quick for r in recordings):
            raise SystemExit(f"every calibration {which}is unusable, calibrate again")
        raise SystemExit(
            f"no calibration {which}yet, record one: "
            f"python -m gaze.calibration --condition {condition or 'normal'}"
        )
    for r in choice.skipped:
        log.warning("not using %s: rated %s", r.path.name, r.verdict)
    if choice.weak:
        name = choice.recording.path.name
        log.warning("only weak calibrations %sexist, using %s anyway", which, name)
    return choice.recording.path


def find_quick(cfg: GazeConfig, base: Path) -> Recording | None:
    """The newest quick recalibration made for this calibration, if any and if enabled."""
    if not cfg.calibration.use_quick:
        return None
    recordings = read_recordings()
    info = next((r for r in recordings if r.path.resolve() == base.resolve()), None)
    quick = quick_for(recordings, info) if info is not None else None
    if quick is None:
        return None
    log.info("correcting %s with the quick recalibration %s", base.name, quick.path.name)
    return load(quick.path)


def recorded_clahe(rec: Recording) -> bool:
    """Whether the calibration was recorded with CLAHE (recordings from before it: no)."""
    return bool(rec.meta.get("config", {}).get("landmarks", {}).get("clahe", False))


def warn_if_clahe_differs(cfg: GazeConfig, rec: Recording) -> bool:
    """CLAHE can move the face points a little: a model learnt without it may be off with it."""
    if recorded_clahe(rec) == cfg.landmarks.clahe:
        return False
    log.warning(
        "%s was recorded with CLAHE %s but landmarks.clahe is now %s: calibrate again "
        "with the current setting for the best accuracy",
        rec.path.name,
        "on" if recorded_clahe(rec) else "off",
        "on" if cfg.landmarks.clahe else "off",
    )
    return True


def make_predictor(
    cfg: GazeConfig, rec: Recording, quick: Recording | None = None
) -> ScreenPredictor:
    m = cfg.model
    try:
        predictor, data = train_predictor(
            rec,
            m.kind,
            m.feature_set,
            cfg.features.blink_threshold,
            m.softness_deg,
            m.threshold_feature,
            quick,
        )
    except ValueError as exc:
        raise SystemExit(f"cannot use calibration {exc}; calibrate again") from None
    train_acc = float((predictor.model.predict(data.x) == data.screen).mean())
    detail = (
        f"{predictor.names[0]} threshold {predictor.model.threshold_:.1f} deg"
        if cfg.model.kind == "threshold"
        else f"features {cfg.model.feature_set}"
    )
    log.info(
        "model %s (%s) trained on %s: %d samples, training accuracy %.1f %%",
        cfg.model.kind, detail, rec.path.name, len(data.screen), 100 * train_acc,
    )  # fmt: skip
    return predictor


def make_point_predictor(
    cfg: GazeConfig, rec: Recording, quick: Recording | None = None
) -> PointPredictor | None:
    p = cfg.point
    if not p.enabled:
        log.info("point model off: x, y sent as the screen centre")
        return None
    try:
        point = train_point_predictor(
            rec, p.feature_set, cfg.features.blink_threshold, p.ridge_alpha, quick
        )
    except ValueError as exc:
        raise SystemExit(f"config error in point: {exc}") from None
    log.info("point model ridge [%s] for screens %s", p.feature_set, sorted(point.models) or "none")
    return point


def find_face_print(rec: Recording, quick: Recording | None) -> tuple[np.ndarray, str] | None:
    """The face print of the calibration in use (the quick one is newer) and whose it is."""
    for source in (quick, rec):
        vec = load_face_print(source.path) if source is not None else None
        if vec is not None and source is not None:
            return vec, source.path.name
    return None


def load_user_print(cfg: GazeConfig, rec: Recording, quick: Recording | None) -> np.ndarray | None:
    """The face print for gaze.main; None when recognition is off or there is no print.

    Without a print recognition cannot work, so it warns and gaze pauses as before."""
    if not cfg.users.recognize:
        return None
    found = find_face_print(rec, quick)
    if found is not None:
        log.info("face print from %s", found[1])
        return found[0]
    names = rec.path.name if quick is None else f"{rec.path.name} or {quick.path.name}"
    log.warning(
        "users.recognize is on but %s has no face print: calibrate again with it on; "
        "pausing as before",
        names,
    )
    return None


def make_selector(cfg: GazeConfig, face_print: np.ndarray | None) -> UserSelector:
    """Recognition off or no print: exactly the old rule (closest face, pause when unclear)."""
    if face_print is None:
        return UserSelector(cfg.users, None, None)
    try:
        embed = FaceEmbedder(cfg.users.recognizer_model)
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from None
    return UserSelector(cfg.users, embed, face_print)


class SelectionLog:
    """Logs changes in who is followed with two or more faces, once, not per frame.

    A frame where MediaPipe misses a face does not reset it: only more than
    hold_s without two faces does, so a flicker is not logged again."""

    def __init__(self, hold_s: float) -> None:
        self._hold_s = hold_s
        self._state: str | None = None  # "user", "paused" or "largest", while 2+ faces
        self._since: float | None = None  # first frame without 2+ faces of the current gap
        self._ranked: list[float] = []  # similarities of the last comparison, best first

    def update(self, t: float, n_faces: int, sel: Selection) -> None:
        if n_faces < 2:
            self._since = t if self._since is None else self._since
            if t - self._since > self._hold_s:
                self._state = None
            return
        self._since = None
        if sel.similarities:
            self._ranked = sorted(sel.similarities, reverse=True)
        state = "user" if sel.recognised else "paused" if sel.paused else "largest"
        if state == self._state or (self._state is None and not sel.similarities):
            return
        self._state = state
        if state == "user":
            if self._ranked:
                log.info(
                    "%d faces: following the calibrated user (similarity %.2f, other %.2f)",
                    n_faces,
                    self._ranked[0],
                    self._ranked[1],
                )
            return
        what = "paused" if state == "paused" else "largest face"
        best = f" (best {self._ranked[0]:.2f})" if self._ranked else ""
        log.info("%d faces: calibrated user not recognised%s: %s", n_faces, best, what)


def run(
    cfg: GazeConfig,
    predictor: ScreenPredictor,
    point: PointPredictor | None = None,
    selector: UserSelector | None = None,
) -> None:
    sender = GazeSender(cfg.udp.host, (cfg.udp.port, cfg.udp.monitor_port))
    smooth = (
        OneEuroFilter(cfg.smoothing.min_cutoff_hz, cfg.smoothing.beta, cfg.smoothing.d_cutoff_hz)
        if cfg.smoothing.enabled
        else None
    )
    log.info(
        "sending to udp://%s:%d (gaze dot :%d), smoothing %s",
        cfg.udp.host, cfg.udp.port, cfg.udp.monitor_port, "on" if smooth else "off",
    )  # fmt: skip
    screens: Counter = Counter()
    user_pause = UserPause(cfg.users.hold_s)
    selector = selector or make_selector(cfg, None)
    selection_log = SelectionLog(cfg.users.hold_s)
    prev_nose, prev_size = None, 0.0  # of the face followed in the last frame
    frames, last_status, detect_ms = 0, time.monotonic(), 0.0
    with Camera(cfg.camera) as cam, LandmarkDetector(cfg.landmarks) as det:
        try:
            while True:
                frame = cam.read(timeout=1.0)
                if frame is None:
                    log.warning("no frame from the camera for 1 s")
                    continue
                t0 = time.perf_counter()
                faces = det.detect(frame)
                detect_ms += (time.perf_counter() - t0) * 1000
                selection = selector.select(frame.t, frame.image, faces)
                selection_log.update(frame.t, len(faces), selection)
                face = selection.face
                paused = user_pause.update(frame.t, selection.paused)
                if face is not None:
                    if smooth is not None and person_changed(
                        prev_nose, prev_size, face, cfg.users.follow_max_eye
                    ):
                        smooth.reset()  # another person's features must not blend into the filter
                    prev_nose, prev_size = face.points[NOSE_TIP], face_size(face)
                else:
                    prev_nose = None
                vector, blink = None, False
                if face is not None:
                    f = extract(face)
                    blink = is_blinking(f, cfg.features.blink_threshold)
                    vector = f.vector()
                    if smooth is not None:
                        vector = smooth_features(smooth, frame.t, vector)
                elif smooth is not None:
                    smooth.reset()
                msg = build_message(
                    frame.t,
                    len(faces),
                    vector,
                    blink,
                    predictor,
                    cfg.model.unsure_below,
                    point,
                    paused,
                )
                sender.send(msg)
                frames += 1
                screens["paused" if paused else "none" if not msg.face else msg.screen] += 1

                now = time.monotonic()
                if now - last_status >= _STATUS_EVERY_S:
                    log.info(
                        "%.1f fps | mediapipe %.1f ms | screens %s | last conf %.2f | sent %d",
                        frames / (now - last_status), detect_ms / max(frames, 1),
                        dict(sorted(screens.items(), key=str)), msg.conf, sender.sent,
                    )  # fmt: skip
                    frames, last_status, detect_ms = 0, now, 0.0
                    screens.clear()
        except KeyboardInterrupt:
            pass
        finally:
            sender.close()


def main() -> None:
    setup_logging("gaze", "%(asctime)s %(message)s")
    parser = argparse.ArgumentParser(description="Run the gaze engine.")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--recording", type=Path, help="calibration to train on (default: newest)")
    which.add_argument("--condition", help="newest calibration with this condition, e.g. normal")
    args = parser.parse_args()
    sigterm_as_keyboard_interrupt()  # Stop in the launcher must restore the camera too
    cfg = load_config()
    path = args.recording or choose_recording(args.condition)
    rec, quick = load(path), find_quick(cfg, path)
    warn_if_clahe_differs(cfg, rec)
    run(
        cfg,
        make_predictor(cfg, rec, quick),
        make_point_predictor(cfg, rec, quick),
        make_selector(cfg, load_user_print(cfg, rec, quick)),
    )


if __name__ == "__main__":
    main()
