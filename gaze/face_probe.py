"""How well does the face print tell the user from another face? Live, nothing saved.

    python -m gaze.face_probe                       # print of the newest calibration
    python -m gaze.face_probe --condition normal
    python -m gaze.face_probe --recording DIR

Once per second logs, for each face (left to right in the image), its size
(pupil distance, px) and its similarity to the calibration's face print, and
what gaze.main would do. At the end: how the most similar face and the other
face scored, for tuning users.match_threshold. Works with users.recognize off
too: it is a measuring tool. Needs a calibration made with users.recognize on.
"""

from __future__ import annotations

import argparse
import logging
import statistics
import time
from pathlib import Path

import numpy as np

from gaze.calibration import load
from gaze.camera import Camera
from gaze.config import load_config
from gaze.features import face_size
from gaze.identity import NOSE_TIP, FaceEmbedder, UserSelector, similarity
from gaze.landmarks import LandmarkDetector
from gaze.main import choose_recording, find_face_print, find_quick
from shared.logs import setup_logging
from shared.signals import sigterm_as_keyboard_interrupt

log = logging.getLogger("gaze.face_probe")

_REPORT_EVERY_S = 1.0


def summarise(best: list[float], other: list[float], threshold: float) -> list[str]:
    """Lines for the end report: frames, median best and median other, above/below threshold."""
    lines = []
    for name, keep in (("above", lambda b: b >= threshold), ("below", lambda b: b < threshold)):
        idx = [i for i, b in enumerate(best) if keep(b)]
        if not idx:
            lines.append(f"most similar face {name} {threshold}: 0 frames")
            continue
        others = [other[i] for i in idx if other[i] == other[i]]
        lines.append(
            f"most similar face {name} {threshold}: {len(idx)} frames, median similarity "
            f"{statistics.median(best[i] for i in idx):.2f}, other face "
            f"{f'{statistics.median(others):.2f}' if others else '-'}"
        )
    return lines


def main() -> None:
    setup_logging("face_probe", "%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--recording", type=Path, help="calibration with a face print")
    which.add_argument("--condition", help="newest calibration with this condition")
    args = parser.parse_args()
    sigterm_as_keyboard_interrupt()
    cfg = load_config()
    path = args.recording or choose_recording(args.condition)
    quick = find_quick(cfg, path)
    found = find_face_print(load(path), quick)
    if found is None:
        raise SystemExit(f"{path.name} has no face print: calibrate with users.recognize: true")
    face_print, source = found
    try:
        embedder = FaceEmbedder(cfg.users.recognizer_model)
    except FileNotFoundError as exc:
        raise SystemExit(str(exc)) from None

    cache: dict[int, np.ndarray] = {}  # one embedding per face and frame, shared with the selector

    def embed(image: np.ndarray, face) -> np.ndarray:
        if id(face) not in cache:
            cache[id(face)] = embedder(image, face)
        return cache[id(face)]

    selector = UserSelector(cfg.users, embed, face_print)
    thr = cfg.users.match_threshold
    best: list[float] = []
    other: list[float] = []
    last = time.monotonic()
    log.info("print from %s; Ctrl+C stops and prints the summary", source)
    with Camera(cfg.camera) as cam, LandmarkDetector(cfg.landmarks) as det:
        try:
            while True:
                frame = cam.read(timeout=1.0)
                if frame is None:
                    continue
                faces = det.detect(frame)
                cache.clear()
                sel = selector.select(frame.t, frame.image, faces)
                if not faces:
                    continue
                sims = [similarity(embed(frame.image, f), face_print) for f in faces]
                ranked = sorted(sims, reverse=True)
                best.append(ranked[0])
                other.append(ranked[1] if len(ranked) > 1 else float("nan"))
                now = time.monotonic()
                if now - last < _REPORT_EVERY_S:
                    continue
                last = now
                order = sorted(range(len(faces)), key=lambda i: faces[i].points[NOSE_TIP][0])
                parts = [f"{face_size(faces[i]):.0f}px sim {sims[i]:.2f}" for i in order]
                what = (
                    "user recognised"
                    if sel.recognised
                    else "paused"
                    if sel.paused
                    else "largest face"
                )
                log.info("%d face(s), left to right: %s -> %s", len(faces), "; ".join(parts), what)
        except KeyboardInterrupt:
            pass
    log.info("summary: %d frames with a face, threshold %.3f", len(best), thr)
    for line in summarise(best, other, thr):
        log.info(line)


if __name__ == "__main__":
    main()
