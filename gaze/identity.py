"""Who is who when two faces are in the frame: a face print (SFace) of the calibrated user.

The print is a 128-number vector, never an image. Enrolment happens during
the calibration (only while exactly one face is seen); live, UserSelector
picks the face that matches the print, and falls back to the old "closest
face / pause when two are equally close" rule whenever it is not sure.
Everything here is pure given the embedding function, so tests need neither
a camera nor the ONNX model."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from gaze.config import UsersConfig
from gaze.features import Face, face_size, primary_face, user_unclear

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
PRINT_FILE = "face_print.npy"
NOSE_TIP = 1
_EYES = (468, 473)  # iris centres
_MOUTH = (61, 291)  # mouth corners

Embed = Callable[[np.ndarray, Face], np.ndarray]


def align_row(face: Face) -> np.ndarray:
    """The 15-value detection row SFace's alignCrop expects, built from MediaPipe points.

    Eyes and mouth corners are sorted by x (image-left first), so it does not
    matter which MediaPipe index is the subject's left or right."""
    p = face.points
    eyes = sorted((p[i] for i in _EYES), key=lambda q: q[0])
    mouth = sorted((p[i] for i in _MOUTH), key=lambda q: q[0])
    x0, y0 = p.min(axis=0)
    x1, y1 = p.max(axis=0)
    row = [x0, y0, x1 - x0, y1 - y0, *eyes[0], *eyes[1], *p[NOSE_TIP], *mouth[0], *mouth[1], 1.0]
    return np.array(row, dtype=np.float32)


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity of two L2-normalised vectors."""
    return float(a @ b)


def _normalised(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    return v / max(float(np.linalg.norm(v)), 1e-9)


class FaceEmbedder:
    """SFace: aligned face crop -> L2-normalised (128,) vector."""

    def __init__(self, model_path: str) -> None:
        import cv2

        model = Path(model_path)
        if not model.is_absolute():
            model = REPO_ROOT / model
        if not model.exists():
            raise FileNotFoundError(f"{model} missing, run: python scripts/download_models.py")
        self._rec = cv2.FaceRecognizerSF.create(str(model), "")

    def __call__(self, image_bgr: np.ndarray, face: Face) -> np.ndarray:
        crop = self._rec.alignCrop(image_bgr, align_row(face))
        return _normalised(self._rec.feature(crop))


class FacePrintCollector:
    """Calibration: samples of the user's face, one every enroll_every_s, one face only.

    Keeps (capture time, vector) pairs. The recorder cannot know which frames
    belong to a recorded calibration point (pauses are known only at the end),
    so the caller picks those afterwards and builds the print with
    build_print. A lock guards the list: the recorder thread appends while the
    UI thread may read."""

    def __init__(self, enroll_every_s: float, embed: Embed) -> None:
        self._every = enroll_every_s
        self._embed = embed
        self._lock = threading.Lock()
        self._samples: list[tuple[float, np.ndarray]] = []
        self._last = float("-inf")

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._samples)

    def offer(self, t: float, image: np.ndarray, faces: list[Face]) -> None:
        if len(faces) != 1 or t - self._last < self._every:
            return
        self._last = t
        vec = _normalised(self._embed(image, faces[0]))
        with self._lock:
            self._samples.append((t, vec))

    def samples(self) -> list[tuple[float, np.ndarray]]:
        with self._lock:
            return list(self._samples)


def build_print(vectors: list[np.ndarray], max_n: int) -> np.ndarray | None:
    """Renormalised mean of at most max_n vectors (evenly spread over the list), None if empty."""
    if not vectors:
        return None
    if len(vectors) > max_n:
        keep = np.linspace(0, len(vectors) - 1, max_n).round().astype(int)
        vectors = [vectors[i] for i in keep]
    return _normalised(np.mean(vectors, axis=0))


def save_face_print(path_dir: Path, vec: np.ndarray) -> None:
    np.save(Path(path_dir) / PRINT_FILE, np.asarray(vec, dtype=np.float32))


def load_face_print(path_dir: Path) -> np.ndarray | None:
    path = Path(path_dir) / PRINT_FILE
    if not path.exists():
        return None
    return np.load(path).astype(np.float32).reshape(-1)


@dataclass(frozen=True, slots=True)
class Selection:
    face: Face | None  # whose gaze to use
    paused: bool  # unclear whose gaze it is, before UserPause's hold
    recognised: bool  # the face is the calibrated user's, by print or by following it
    similarities: tuple[float, ...] = ()  # per face, in the order of `faces`; empty if not computed


def follow_distance(cfg: UsersConfig, size: float) -> float:
    """How far (px) a face may move between frames and still be the same person."""
    return cfg.follow_max_eye * size


def person_changed(
    prev_nose: np.ndarray | None, prev_size: float, face: Face, follow_max_eye: float
) -> bool:
    """The followed face is not the one of the last frame: no face before, or it jumped."""
    if prev_nose is None:
        return True
    return float(np.linalg.norm(face.points[NOSE_TIP] - prev_nose)) > follow_max_eye * prev_size


class UserSelector:
    """The live decision: which of the faces in the frame is the user.

    Once the user is recognised, their nose position is remembered and followed
    frame by frame (even through frames with one face, where a bare "use the
    one face" would hand a stranger's gaze through the moment the user's face
    is missed). Every recheck_s all faces are compared with the print again."""

    def __init__(self, cfg: UsersConfig, embed: Embed | None, face_print: np.ndarray | None):
        self._cfg = cfg
        self._embed = embed
        self._print = face_print if embed is not None else None
        self._nose: np.ndarray | None = None  # the user's nose when last seen, None = not known
        self._size = 0.0  # pupil distance of that face
        self._seen_at = float("-inf")  # when it was last seen
        self._checked_at = float("-inf")  # last time every face was compared with the print

    def _fallback(self, faces: list[Face], sims: tuple[float, ...] = ()) -> Selection:
        paused = self._cfg.pause_when_unclear and user_unclear(faces, self._cfg.other_face_ratio)
        return Selection(primary_face(faces), paused, False, sims)

    def _remember(self, t: float, face: Face) -> None:
        self._nose = face.points[NOSE_TIP].copy()
        self._size = face_size(face)
        self._seen_at = t

    def _nearest(self, faces: list[Face]) -> tuple[int, float]:
        assert self._nose is not None
        dist = [float(np.linalg.norm(f.points[NOSE_TIP] - self._nose)) for f in faces]
        i = int(np.argmin(dist))
        return i, dist[i]

    def select(self, t: float, image: np.ndarray, faces: list[Face]) -> Selection:
        n = len(faces)
        if self._print is None:
            if n == 0:
                return Selection(None, False, False)
            return Selection(faces[0], False, False) if n == 1 else self._fallback(faces)
        if n == 0:
            if self._nose is not None and t - self._seen_at > self._cfg.hold_s:
                self._nose = None  # gone for good
            return Selection(None, False, False)
        reach = follow_distance(self._cfg, self._size)
        if n == 1:
            if self._nose is None:
                return Selection(faces[0], False, False)
            if self._nearest(faces)[1] <= reach:
                self._remember(t, faces[0])
                return Selection(faces[0], False, True)
            self._nose = None  # the user is gone and a stranger is alone: pause (UserPause holds)
            return Selection(faces[0], True, False)

        due = t - self._checked_at >= self._cfg.recheck_s
        if not due and self._nose is not None:
            i, dist = self._nearest(faces)
            if dist <= reach:
                self._remember(t, faces[i])
                return Selection(faces[i], False, True)
            due = True  # lost it: look again now
        if not due:
            return self._fallback(faces)  # not recognised last time; retry at the next recheck
        return self._recognise(t, image, faces)

    def _recognise(self, t: float, image: np.ndarray, faces: list[Face]) -> Selection:
        assert self._embed is not None and self._print is not None
        self._checked_at = t
        sims = tuple(similarity(self._embed(image, f), self._print) for f in faces)
        order = sorted(range(len(faces)), key=lambda i: sims[i], reverse=True)
        best, second = sims[order[0]], sims[order[1]]
        c = self._cfg
        if best >= c.match_threshold and best - second >= c.match_margin:
            face = faces[order[0]]
            self._remember(t, face)
            return Selection(face, False, True, sims)
        self._nose = None
        return self._fallback(faces, sims)
