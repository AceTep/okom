"""Gaze point accuracy within a screen from saved calibration recordings.

    python -m eval.point_accuracy              # every recording in data/calibration
    python -m eval.point_accuracy DIR [DIR..]  # chosen recordings

Leave-one-point-out per screen: the model of a screen is trained on its other
calibration points and tested on the held-out one, so every prediction is for
a place the model has not seen. The error is the distance in pixels between
the predicted and the true point, per camera frame, before any smoothing in
app/. "centre" always answers the middle of the screen: the floor to beat.

With two or more recordings of the same screens, also train on one and test
on another: the user sits a little differently each time, which within one
recording cannot show (posture features look best there and worst here).
"""

from __future__ import annotations

import argparse
import itertools
import logging
from pathlib import Path

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

from gaze.calibration import list_recordings, load
from gaze.config import load_config
from gaze.models import (
    FEATURE_SETS,
    MIN_POINTS_FOR_POINT_MODEL,
    build_dataset,
    make_point_ridge,
    point_error_px,
    point_leave_one_point_out,
)

log = logging.getLogger("eval.point_accuracy")


class Centre:
    """Predicts the mean of the training points: the baseline."""

    def fit(self, x: np.ndarray, y: np.ndarray) -> Centre:
        self.mean_ = y.mean(axis=0)
        return self

    def predict(self, x: np.ndarray) -> np.ndarray:
        return np.tile(self.mean_, (len(x), 1))


def make_poly_ridge():
    return make_pipeline(StandardScaler(), PolynomialFeatures(2), Ridge(alpha=10.0))


def make_mlp():
    return make_pipeline(
        StandardScaler(),
        MLPRegressor(hidden_layer_sizes=(16,), alpha=1e-2, max_iter=2000, random_state=0),
    )


def candidates():
    yield "centre", Centre, FEATURE_SETS["head"]
    for set_name, names in FEATURE_SETS.items():
        yield f"ridge [{set_name}]", make_point_ridge, names
        yield f"ridge-poly2 [{set_name}]", make_poly_ridge, names
    yield "mlp [head+eyes]", make_mlp, FEATURE_SETS["head+eyes"]


def coverage_problem(rec, blink: float) -> str | None:
    """Why a recording cannot be used for the point models, or None.

    Every screen needs a face on a few points, or its model cannot be trained."""
    data = build_dataset([rec], FEATURE_SETS["head"], blink)
    for s, screen in enumerate(rec.meta["screens"]):
        points = len(np.unique(data.group[data.screen == s]))
        if points < MIN_POINTS_FOR_POINT_MODEL:
            return (
                f"screen {s} ({screen['name']}) has a face on {points} point(s), "
                f"need at least {MIN_POINTS_FOR_POINT_MODEL}"
            )
    return None


def errors(rec, names, factory, blink: float) -> np.ndarray | None:
    data = build_dataset([rec], names, blink)
    sizes = np.array([(s["w"], s["h"]) for s in rec.meta["screens"]], dtype=np.float64)
    try:
        pred = point_leave_one_point_out(data, factory)
    except ValueError as exc:
        log.error("  cannot evaluate: %s (need %d)", exc, MIN_POINTS_FOR_POINT_MODEL)
        return None
    return point_error_px(pred, data.target, sizes[data.screen])


def layout(rec) -> tuple:
    return tuple((s["name"], s["w"], s["h"]) for s in rec.meta["screens"])


def cross_errors(train, test, names, factory, blink: float) -> np.ndarray:
    a = build_dataset([train], names, blink)
    b = build_dataset([test], names, blink)
    pred = np.full_like(b.target, np.nan)
    for s in np.unique(b.screen):
        model = factory().fit(a.x[a.screen == s], a.target[a.screen == s])
        pred[b.screen == s] = model.predict(b.x[b.screen == s])
    sizes = np.array([(w, h) for _, w, h in layout(test)], dtype=np.float64)
    return point_error_px(pred, b.target, sizes[b.screen])


def cross(recs, blink: float) -> None:
    pairs = [(a, b) for a, b in itertools.permutations(recs, 2) if layout(a) == layout(b)]
    if not pairs:
        return
    log.info("=== train on one recording, test on another (%d pairs, same screens)", len(pairs))
    for label, factory, names in candidates():
        if label.startswith("mlp"):
            continue  # slow, and no better within a recording
        medians = [float(np.median(cross_errors(a, b, names, factory, blink))) for a, b in pairs]
        log.info(
            "  %-30s median %4.0f px   worst pair %4.0f px",
            label,
            np.median(medians),
            max(medians),
        )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("recordings", nargs="*", type=Path)
    args = parser.parse_args()
    paths = args.recordings or list_recordings()
    if not paths:
        raise SystemExit(
            "no recordings, record one with: python -m gaze.calibration --condition normal"
        )
    blink = load_config().features.blink_threshold
    summary: dict[str, list[float]] = {}
    recs = []
    for path in paths:
        rec = load(path)
        sizes = ", ".join(f"{s['name']} {s['w']}x{s['h']}" for s in rec.meta["screens"])
        log.info("=== %s (%s)", rec.path.name, sizes)
        problem = coverage_problem(rec, blink)
        if problem:
            log.error("  cannot evaluate: %s", problem)
            continue
        recs.append(rec)
        for label, factory, names in candidates():
            err = errors(rec, names, factory, blink)
            if err is None:
                break
            summary.setdefault(label, []).append(float(np.median(err)))
            log.info(
                "  %-30s median %4.0f px   mean %4.0f px   90 %% within %4.0f px",
                label,
                np.median(err),
                err.mean(),
                np.percentile(err, 90),
            )
    if len(recs) > 1:
        log.info("=== median error over recordings (median of the per-recording medians)")
        for label, values in sorted(summary.items(), key=lambda kv: np.median(kv[1])):
            log.info("  %-30s %4.0f px   (%s)", label, np.median(values), len(values))
        cross(recs, blink)


if __name__ == "__main__":
    main()
