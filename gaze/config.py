"""Typed view of gaze/config.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from shared.config import load_dataclass

DEFAULT_PATH = Path(__file__).with_name("config.yaml")


@dataclass(frozen=True, slots=True)
class CameraConfig:
    device: int
    width: int
    height: int
    fps: int
    fourcc: str
    fixed_framerate: bool


@dataclass(frozen=True, slots=True)
class LandmarksConfig:
    model_path: str
    num_faces: int
    min_detection_confidence: float
    min_presence_confidence: float
    min_tracking_confidence: float
    quiet_native_logs: bool
    clahe: bool
    clahe_clip: float
    clahe_tiles: int


@dataclass(frozen=True, slots=True)
class FeaturesConfig:
    blink_threshold: float


@dataclass(frozen=True, slots=True)
class UsersConfig:
    pause_when_unclear: bool
    other_face_ratio: float
    hold_s: float


@dataclass(frozen=True, slots=True)
class CalibrationConfig:
    grid_cols: int
    grid_rows: int
    margin: float
    countdown_s: float
    settle_s: float
    record_s: float
    face_warning_s: float
    good_accuracy: float
    pause_on_problems: bool
    wrong_screen_check: bool
    wrong_screen_after_s: float
    wrong_screen_conf: float
    max_pause_s: float
    use_quick: bool


@dataclass(frozen=True, slots=True)
class UdpConfig:
    host: str
    port: int
    monitor_port: int


@dataclass(frozen=True, slots=True)
class ModelConfig:
    kind: str
    feature_set: str
    threshold_feature: str
    softness_deg: float
    unsure_below: float


@dataclass(frozen=True, slots=True)
class PointConfig:
    enabled: bool
    feature_set: str
    ridge_alpha: float


@dataclass(frozen=True, slots=True)
class PointSmoothingConfig:
    enabled: bool
    kind: str
    mean_n: int
    min_cutoff_hz: float
    beta: float
    d_cutoff_hz: float
    reset_after_s: float
    ease_s: float


@dataclass(frozen=True, slots=True)
class MonitorConfig:
    stale_s: float
    dot_radius_px: int
    smoothing: PointSmoothingConfig


@dataclass(frozen=True, slots=True)
class SmoothingConfig:
    enabled: bool
    min_cutoff_hz: float
    beta: float
    d_cutoff_hz: float


@dataclass(frozen=True, slots=True)
class GazeConfig:
    camera: CameraConfig
    landmarks: LandmarksConfig
    features: FeaturesConfig
    users: UsersConfig
    calibration: CalibrationConfig
    udp: UdpConfig
    model: ModelConfig
    point: PointConfig
    monitor: MonitorConfig
    smoothing: SmoothingConfig


def load_config(path: Path | str = DEFAULT_PATH) -> GazeConfig:
    return load_dataclass(GazeConfig, path)
