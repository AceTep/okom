"""Does CLAHE help in this light? Every camera frame through MediaPipe twice: without and with.

    python -m gaze.clahe_probe            # 20 s; look at one spot on the screen
    python -m gaze.clahe_probe --seconds 40

Reports, for each way:
- face found: share of frames in which MediaPipe found a face
- jitter: median frame-to-frame change of the head pitch (degrees) and of the
  iris position in the eye (in % of the eye width), while the user looks at one
  spot. Less jitter = steadier points = a steadier gaze estimate.
- time: MediaPipe (plus CLAHE) per frame

Nothing is saved: no frames, no points. Running MediaPipe twice halves the
frame rate here, so this is a measuring tool, not how gaze.main runs.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import statistics
import time
from dataclasses import dataclass, field

from gaze.camera import Camera
from gaze.config import load_config
from gaze.features import extract, is_blinking, primary_face
from gaze.landmarks import LandmarkDetector
from shared.logs import setup_logging
from shared.signals import sigterm_as_keyboard_interrupt

log = logging.getLogger("gaze.clahe_probe")


@dataclass
class Tally:
    """One way of feeding MediaPipe (plain or CLAHE): what it found, frame by frame."""

    frames: int = 0
    faces: int = 0
    ms: list[float] = field(default_factory=list)
    pitch: list[float] = field(default_factory=list)  # per frame with a face, in order
    iris: list[float] = field(default_factory=list)

    def add(self, found, ms: float, blink_threshold: float) -> None:
        self.frames += 1
        self.ms.append(ms)
        if found is None:
            self.pitch.append(float("nan"))
            self.iris.append(float("nan"))
            return
        self.faces += 1
        f = extract(found)
        steady = not is_blinking(f, blink_threshold)
        self.pitch.append(f.pitch if steady else float("nan"))
        self.iris.append((f.iris_h_right + f.iris_h_left) / 2 if steady else float("nan"))

    def summary(self) -> dict:
        return {
            "face found %": 100 * self.faces / self.frames if self.frames else 0.0,
            "pitch jitter deg": jitter(self.pitch),
            "iris jitter %": None if jitter(self.iris) is None else 100 * jitter(self.iris),
            "ms per frame": statistics.median(self.ms) if self.ms else None,
        }


def jitter(values: list[float]) -> float | None:
    """Median absolute change between consecutive frames that both have a value."""
    steps = [
        abs(b - a) for a, b in zip(values, values[1:], strict=False) if a == a and b == b
    ]  # x == x is False only for NaN
    return statistics.median(steps) if steps else None


def main() -> None:
    setup_logging("clahe_probe", "%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=20.0)
    args = parser.parse_args()
    sigterm_as_keyboard_interrupt()
    cfg = load_config()
    plain_cfg = dataclasses.replace(cfg.landmarks, clahe=False)
    clahe_cfg = dataclasses.replace(cfg.landmarks, clahe=True)
    tallies = {"plain": Tally(), "CLAHE": Tally()}
    blink = cfg.features.blink_threshold
    log.info("look at one spot on the screen for %.0f s (Ctrl+C stops early)", args.seconds)
    with (
        Camera(cfg.camera) as cam,
        LandmarkDetector(plain_cfg) as plain,
        LandmarkDetector(clahe_cfg) as boosted,
    ):
        end = time.monotonic() + args.seconds
        try:
            while time.monotonic() < end:
                frame = cam.read(timeout=1.0)
                if frame is None:
                    continue
                for name, det in (("plain", plain), ("CLAHE", boosted)):
                    t0 = time.perf_counter()
                    face = primary_face(det.detect(frame))
                    tallies[name].add(face, (time.perf_counter() - t0) * 1000, blink)
        except KeyboardInterrupt:
            pass
    log.info("%-8s %8s %12s %12s %10s", "", "face %", "pitch jitter", "iris jitter", "ms/frame")
    for name, tally in tallies.items():
        s = tally.summary()

        def fmt(v, unit: str) -> str:
            return "-" if v is None else f"{v:.2f}{unit}"

        log.info(
            "%-8s %7.1f%% %12s %12s %10s   (%d frames)",
            name,
            s["face found %"],
            fmt(s["pitch jitter deg"], " deg"),
            fmt(s["iris jitter %"], " %"),
            fmt(s["ms per frame"], ""),
            tally.frames,
        )


if __name__ == "__main__":
    main()
