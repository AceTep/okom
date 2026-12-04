"""Screen classifiers and an honest way to measure them.

Consecutive frames looking at the same point are nearly identical, so a
random train/test split would leak and inflate accuracy. Evaluation therefore
holds out whole calibration points: train on all other points, test on the
held-out one (leave-one-point-out), or train on one recording and test on
another.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.neighbors import KNeighborsClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from gaze.calibration import Recording
from gaze.features import FEATURE_NAMES, is_blinking
from gaze.targets import layout_axis

HEAD = ("pitch", "yaw", "roll")
EYES = ("iris_h_right", "iris_v_right", "iris_h_left", "iris_v_left")
# Where the head is, not where it points: depends on how the user sits.
POSTURE = ("head_x", "head_y", "head_z", "eye_distance_px")
# How far the eyelids are closed (blink blendshapes below the blink threshold):
# they drop when looking down, which helps the vertical part of the gaze point.
LIDS = ("blink_right", "blink_left")

FEATURE_SETS: dict[str, tuple[str, ...]] = {
    "head": HEAD,
    "eyes": EYES,
    "head+eyes": HEAD + EYES,
    "head+eyes+posture": HEAD + EYES + POSTURE,
    "head+eyes+lids": HEAD + EYES + LIDS,
}


THRESHOLD_FEATURES = ("auto", "pitch", "yaw")


def threshold_feature(setting: str, screens: Sequence[dict]) -> str:
    """Head angle the threshold model splits on: pitch for stacked screens, yaw for side by side.

    `screens` is the list stored in a recording's meta.json (name, x, y, w, h). With
    "auto" the choice follows the layout of the first two screens; "pitch" and "yaw" force it.
    """
    if setting not in THRESHOLD_FEATURES:
        raise ValueError(
            f"model.threshold_feature must be one of {THRESHOLD_FEATURES}, got {setting!r}"
        )
    if setting != "auto":
        return setting
    if len(screens) < 2:
        return "pitch"
    a, b = screens[0], screens[1]
    rect_a = (a["x"], a["y"], a["w"], a["h"])
    rect_b = (b["x"], b["y"], b["w"], b["h"])
    return "pitch" if layout_axis(rect_a, rect_b) == "vertical" else "yaw"


class ThresholdClassifier:
    """Two screens split by one threshold on one feature. The simplest baseline."""

    def fit(self, x: np.ndarray, y: np.ndarray) -> ThresholdClassifier:
        v = x[:, 0]
        self.classes_ = np.unique(y)
        if len(self.classes_) != 2:
            raise ValueError("threshold classifier needs exactly two classes")
        lo, hi = self.classes_
        best = (-1.0, 0.0, True)
        candidates = np.unique(v)
        mids = (candidates[:-1] + candidates[1:]) / 2 if len(candidates) > 1 else candidates
        for thr in mids:
            for below_is_lo in (True, False):
                pred = np.where((v < thr) == below_is_lo, lo, hi)
                acc = float(np.mean(pred == y))
                if acc > best[0]:
                    best = (acc, float(thr), below_is_lo)
        _, self.threshold_, self.below_is_lo_ = best
        return self

    def predict(self, x: np.ndarray) -> np.ndarray:
        lo, hi = self.classes_
        return np.where((x[:, 0] < self.threshold_) == self.below_is_lo_, lo, hi)


def make_logreg():
    return make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))


def make_knn():
    """k nearest neighbours: no shape assumed at all, a check on the linear models."""
    return make_pipeline(StandardScaler(), KNeighborsClassifier(n_neighbors=15))


def make_mlp():
    """A small neural network: can bend the border between screens."""
    return make_pipeline(
        StandardScaler(),
        MLPClassifier(hidden_layer_sizes=(16,), alpha=1e-2, max_iter=2000, random_state=0),
    )


MODELS: dict[str, tuple[Callable[[], object], tuple[str, ...] | None]] = {
    # name: (factory, fixed feature set or None = try every FEATURE_SETS entry)
    "threshold(pitch)": (ThresholdClassifier, ("pitch",)),
    "threshold(yaw)": (ThresholdClassifier, ("yaw",)),
    "logreg": (make_logreg, None),
    "knn": (make_knn, HEAD),
    "knn+eyes": (make_knn, HEAD + EYES),
    "mlp": (make_mlp, HEAD),
    "mlp+eyes": (make_mlp, HEAD + EYES),
}


@dataclass
class Dataset:
    x: np.ndarray  # (N, F) selected features
    screen: np.ndarray  # (N,) label
    group: np.ndarray  # (N,) one id per (recording, screen, point): the unit held out
    row: np.ndarray  # (N,) row of the point within its screen, 0 = top
    target: np.ndarray  # (N, 2) the point's x, y within its screen, 0..1
    t: np.ndarray  # (N,) capture time, for replaying samples in order
    names: tuple[str, ...]
    skipped_no_face: int
    skipped_blink: int


def build_dataset(
    recordings: Sequence[Recording], names: Sequence[str], blink_threshold: float
) -> Dataset:
    cols = [FEATURE_NAMES.index(n) for n in names]
    xs, screens, groups, rows, targets, times = [], [], [], [], [], []
    no_face = blink = 0
    for r_i, rec in enumerate(recordings):
        y_rounded = np.round(rec.y.astype(np.float64), 4)
        row_of_sample = np.searchsorted(np.unique(y_rounded), y_rounded)
        for i, f in enumerate(rec.features()):
            if f is None:
                no_face += 1
                continue
            if is_blinking(f, blink_threshold):
                blink += 1
                continue
            xs.append(f.vector()[cols])
            screens.append(int(rec.screen[i]))
            groups.append(r_i * 10_000 + int(rec.screen[i]) * 100 + int(rec.point[i]))
            rows.append(int(row_of_sample[i]))
            targets.append((float(rec.x[i]), float(rec.y[i])))
            times.append(float(rec.t[i]))
    return Dataset(
        x=np.array(xs).reshape(-1, len(cols)),
        screen=np.array(screens),
        group=np.array(groups),
        row=np.array(rows),
        target=np.array(targets, dtype=np.float64).reshape(-1, 2),
        t=np.array(times, dtype=np.float64),
        names=tuple(names),
        skipped_no_face=no_face,
        skipped_blink=blink,
    )


def with_quick(base: Dataset, quick: Dataset) -> Dataset:
    """base plus a quick recording's samples, repeated so both weigh the same in training.

    Weighed per screen, because the point models are trained per screen: a quick
    run that lost frames on one screen must not count less there and more on the
    other. The quick samples show how the user sits today, the base covers the
    whole screen; measured on old/new recording pairs, this cut the share of
    wrong windows of an old calibration from 9-17 % to 2-4 % (docs/dnevnik.md)."""
    parts = [base]
    for s in np.unique(quick.screen):
        on = quick.screen == s
        k = max(1, round(int(np.sum(base.screen == s)) / int(on.sum())))
        parts += [_take(quick, on, group_offset=1_000_000)] * k  # never a base point's unit
    return Dataset(
        x=np.concatenate([d.x for d in parts]),
        screen=np.concatenate([d.screen for d in parts]),
        group=np.concatenate([d.group for d in parts]),
        row=np.concatenate([d.row for d in parts]),
        target=np.concatenate([d.target for d in parts]),
        t=np.concatenate([d.t for d in parts]),
        names=base.names,
        skipped_no_face=base.skipped_no_face + quick.skipped_no_face,
        skipped_blink=base.skipped_blink + quick.skipped_blink,
    )


def _take(d: Dataset, mask: np.ndarray, group_offset: int = 0) -> Dataset:
    return Dataset(
        x=d.x[mask],
        screen=d.screen[mask],
        group=d.group[mask] + group_offset,
        row=d.row[mask],
        target=d.target[mask],
        t=d.t[mask],
        names=d.names,
        skipped_no_face=0,
        skipped_blink=0,
    )


def training_data(
    recording: Recording, quick: Recording | None, names: Sequence[str], blink_threshold: float
) -> Dataset:
    data = build_dataset([recording], names, blink_threshold)
    if quick is not None:
        data = with_quick(data, build_dataset([quick], names, blink_threshold))
    return data


def coverage_problem(data: Dataset, min_points: int = 2) -> str | None:
    """Why the data cannot be evaluated, or None if it can."""
    screens = np.unique(data.screen)
    if len(screens) < 2:
        return f"samples with a face on {len(screens)} screen(s), need at least 2"
    for s in screens:
        points = len(np.unique(data.group[data.screen == s]))
        if points < min_points:
            return f"screen {s} has a face on only {points} point(s), need at least {min_points}"
    return None


def leave_one_point_out(data: Dataset, factory: Callable[[], object]) -> np.ndarray:
    """Prediction for every sample from a model that never saw that sample's point."""
    problem = coverage_problem(data)
    if problem:
        raise ValueError(problem)
    pred = np.empty_like(data.screen)
    for g in np.unique(data.group):
        test = data.group == g
        model = factory().fit(data.x[~test], data.screen[~test])
        pred[test] = model.predict(data.x[test])
    return pred


def train_test(train: Dataset, test: Dataset, factory: Callable[[], object]) -> np.ndarray:
    return factory().fit(train.x, train.screen).predict(test.x)


def threshold_proba(model: ThresholdClassifier, x: np.ndarray, softness: float) -> np.ndarray:
    """Class probabilities for the threshold model: 0.5 on the threshold, -> 1 away from it.

    p(lo) = sigmoid(signed distance / softness), where the sign points to lo's side.
    """
    distance = (model.threshold_ - x[:, 0]) if model.below_is_lo_ else (x[:, 0] - model.threshold_)
    p_lo = 1.0 / (1.0 + np.exp(-distance / softness))
    return np.column_stack([p_lo, 1.0 - p_lo])


class ScreenPredictor:
    """A trained screen model applied to one Features vector at a time."""

    def __init__(self, kind: str, names: tuple[str, ...], model, softness: float) -> None:
        self.kind = kind
        self.names = names
        self.model = model
        self.softness = softness
        self._cols = [FEATURE_NAMES.index(n) for n in names]

    @property
    def classes(self) -> np.ndarray:
        return self.model.classes_

    def predict(self, vector: np.ndarray) -> tuple[int, float]:
        """(screen, confidence) for a full feature vector (FEATURE_NAMES order)."""
        x = np.asarray(vector, dtype=np.float64)[self._cols].reshape(1, -1)
        if isinstance(self.model, ThresholdClassifier):
            proba = threshold_proba(self.model, x, self.softness)[0]
        else:
            proba = self.model.predict_proba(x)[0]
        best = int(np.argmax(proba))
        return int(self.classes[best]), float(proba[best])


def train_predictor(
    recording: Recording,
    kind: str,
    feature_set: str,
    blink_threshold: float,
    softness: float,
    threshold_setting: str = "auto",
    quick: Recording | None = None,
) -> tuple[ScreenPredictor, Dataset]:
    if kind == "threshold":
        names: tuple[str, ...] = (threshold_feature(threshold_setting, recording.meta["screens"]),)
        model = ThresholdClassifier()
    elif kind == "logreg":
        if feature_set not in FEATURE_SETS:
            raise ValueError(
                f"unknown feature set {feature_set!r}, choose from {list(FEATURE_SETS)}"
            )
        names = FEATURE_SETS[feature_set]
        model = make_logreg()
    else:
        raise ValueError(f"unknown model kind {kind!r}, choose threshold or logreg")
    data = training_data(recording, quick, names, blink_threshold)
    problem = coverage_problem(data)
    if problem:
        raise ValueError(f"{recording.path.name}: {problem}")
    model.fit(data.x, data.screen)
    return ScreenPredictor(kind, names, model, softness), data


@dataclass(frozen=True, slots=True)
class Quality:
    """How usable a fresh calibration is, with a message the user can act on."""

    verdict: str  # "good" | "weak" | "unusable"
    accuracy: float | None  # leave-one-point-out accuracy of the configured model
    model: str
    message: str
    no_face_fraction: float

    def as_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "accuracy": self.accuracy,
            "model": self.model,
            "message": self.message,
            "no_face_fraction": self.no_face_fraction,
        }


def assess(
    recording: Recording,
    kind: str,
    feature_set: str,
    blink_threshold: float,
    good_accuracy: float,
    threshold_setting: str = "auto",
) -> Quality:
    """Check a recording right after it was made, the same way eval.screen_accuracy does."""
    if kind == "threshold":
        names: tuple[str, ...] = (threshold_feature(threshold_setting, recording.meta["screens"]),)
        label = f"threshold({names[0]})"
    else:
        names = FEATURE_SETS[feature_set]
        label = f"{kind} [{feature_set}]"
    no_face = float(np.mean(~recording.has_face)) if len(recording.has_face) else 1.0
    data = build_dataset([recording], names, blink_threshold)

    screen_names = [s["name"] for s in recording.meta["screens"]]
    total_points = int(recording.point.max()) if len(recording.point) else 0
    for index, name in enumerate(screen_names):
        seen = len(np.unique(data.group[data.screen == index]))
        if seen < 2:
            message = (
                f"face seen at only {seen} of {total_points} points on screen {index} ({name}): "
                "look at that screen during its part and make sure the camera sees your face"
            )
            return Quality("unusable", None, label, message, no_face)

    factory = ThresholdClassifier if kind == "threshold" else make_logreg
    accuracy = float(np.mean(leave_one_point_out(data, factory) == data.screen))
    hint = ""
    if no_face > 0.2:
        hint = f"; no face in {100 * no_face:.0f} % of samples, check the light"
    if accuracy >= good_accuracy:
        message = f"screens told apart in {100 * accuracy:.1f} % of frames{hint}"
        return Quality("good", accuracy, label, message, no_face)
    message = (
        f"screens told apart in only {100 * accuracy:.1f} % of frames: they look too alike "
        f"to the camera. Follow the dot on each screen and calibrate again{hint}"
    )
    return Quality("weak", accuracy, label, message, no_face)


# ---- gaze point within a screen --------------------------------------------
# One linear model per screen maps head angles and iris positions to (x, y) in
# 0..1. Measured on the calibrations (see docs/dnevnik.md): a plain ridge on
# head+eyes is the most even across recordings; polynomial terms did not help.

MIN_POINTS_FOR_POINT_MODEL = 3


def make_point_ridge(alpha: float = 1.0):
    return make_pipeline(StandardScaler(), Ridge(alpha=alpha))


def point_leave_one_point_out(data: Dataset, factory: Callable[[], object]) -> np.ndarray:
    """(N, 2) point for every sample from its screen's model that never saw that sample's point."""
    pred = np.full_like(data.target, np.nan)
    for s in np.unique(data.screen):
        on = data.screen == s
        groups = np.unique(data.group[on])
        if len(groups) < MIN_POINTS_FOR_POINT_MODEL:
            raise ValueError(f"screen {s} has a face on only {len(groups)} point(s)")
        for g in groups:
            test = data.group == g
            model = factory().fit(data.x[on & ~test], data.target[on & ~test])
            pred[test] = model.predict(data.x[test])
    return pred


def point_error_px(pred: np.ndarray, target: np.ndarray, size_px: np.ndarray) -> np.ndarray:
    """Distance in pixels between predicted and true points; size_px is (N, 2) screen w, h."""
    return np.hypot(*((pred - target) * size_px).T)


class PointPredictor:
    """Where on its screen the user looks, for one Features vector at a time."""

    def __init__(self, names: tuple[str, ...], models: dict[int, object]) -> None:
        self.names = names
        self.models = models
        self._cols = [FEATURE_NAMES.index(n) for n in names]

    def predict(self, vector: np.ndarray, screen: int) -> tuple[float, float]:
        """(x, y) within the screen, 0..1; the centre for a screen without a model."""
        model = self.models.get(screen)
        if model is None:
            return 0.5, 0.5
        x = np.asarray(vector, dtype=np.float64)[self._cols].reshape(1, -1)
        px, py = np.clip(model.predict(x)[0], 0.0, 1.0)
        return float(px), float(py)


def train_point_predictor(
    recording: Recording,
    feature_set: str,
    blink_threshold: float,
    alpha: float,
    quick: Recording | None = None,
) -> PointPredictor:
    if feature_set not in FEATURE_SETS:
        raise ValueError(f"unknown feature set {feature_set!r}, choose from {list(FEATURE_SETS)}")
    names = FEATURE_SETS[feature_set]
    data = training_data(recording, quick, names, blink_threshold)
    models = {}
    for s in np.unique(data.screen):
        on = data.screen == s
        if len(np.unique(data.group[on])) >= MIN_POINTS_FOR_POINT_MODEL:
            models[int(s)] = make_point_ridge(alpha).fit(data.x[on], data.target[on])
    return PointPredictor(names, models)
