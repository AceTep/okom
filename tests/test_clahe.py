"""CLAHE before MediaPipe: what it does to an image, and the calibration check."""

import dataclasses
import logging

import cv2
import numpy as np
import pytest

from gaze.config import load_config
from gaze.landmarks import make_clahe, to_rgb


def half_shadow() -> np.ndarray:
    """A face-like gradient, its right half in deep shadow."""
    x = np.tile(np.linspace(60, 120, 320, dtype=np.float32), (240, 1))
    img = np.stack([x, x, x], axis=2)
    img[:, 160:] *= 0.15
    img[100:140, 200:240] += 6  # a faint detail (an eye) in the shadow
    return img.astype(np.uint8)


def test_off_is_a_plain_colour_conversion() -> None:
    cfg = load_config().landmarks
    assert make_clahe(dataclasses.replace(cfg, clahe=False)) is None
    img = half_shadow()
    assert np.array_equal(to_rgb(img), cv2.cvtColor(img, cv2.COLOR_BGR2RGB))


def test_clahe_brings_out_detail_in_the_shadow() -> None:
    cfg = dataclasses.replace(load_config().landmarks, clahe=True)
    img = half_shadow()
    plain, boosted = to_rgb(img), to_rgb(img, make_clahe(cfg))
    assert plain.shape == boosted.shape and boosted.dtype == np.uint8

    def eye_contrast(rgb: np.ndarray) -> float:
        grey = rgb.mean(axis=2)
        return float(grey[100:140, 200:240].mean() - grey[100:140, 250:290].mean())

    assert eye_contrast(boosted) > 1.2 * eye_contrast(plain)  # limited on purpose (clip 2.0)
    assert boosted[:, 160:].mean() > plain[:, 160:].mean()  # the dark half is lifted


def test_warning_when_calibration_and_config_differ(caplog) -> None:
    from types import SimpleNamespace

    from gaze.main import recorded_clahe, warn_if_clahe_differs

    cfg = load_config()
    on = dataclasses.replace(cfg, landmarks=dataclasses.replace(cfg.landmarks, clahe=True))
    old = SimpleNamespace(path=SimpleNamespace(name="old"), meta={"config": {"landmarks": {}}})
    assert recorded_clahe(old) is False  # recordings from before CLAHE existed
    caplog.set_level(logging.WARNING)
    assert not warn_if_clahe_differs(cfg, old)
    assert warn_if_clahe_differs(on, old)
    assert "calibrate again" in caplog.text


def test_probe_jitter_skips_gaps() -> None:
    from gaze.clahe_probe import jitter

    nan = float("nan")
    assert jitter([1.0, 1.5, nan, 3.0, 3.1]) == pytest.approx(0.3)  # 0.5 and 0.1, not the gap
    assert jitter([nan, nan]) is None
