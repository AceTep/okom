"""Typed view of app/config.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from shared.config import load_dataclass

DEFAULT_PATH = Path(__file__).with_name("config.yaml")


@dataclass(frozen=True, slots=True)
class UdpConfig:
    host: str
    port: int


@dataclass(frozen=True, slots=True)
class DecisionConfig:
    dwell_s: float
    cooldown_s: float
    min_conf: float
    max_gap_s: float


TARGET_MODES = ("screen", "window")
TRIGGERS = ("dwell", "typing")


@dataclass(frozen=True, slots=True)
class TargetConfig:
    mode: str
    dead_zone_px: float
    refresh_s: float
    settle_s: float
    trigger: str

    def __post_init__(self) -> None:  # fail at start-up, not at the first gaze sample
        if self.mode not in TARGET_MODES:
            raise ValueError(f"target.mode must be one of {TARGET_MODES}, got {self.mode!r}")
        if self.trigger not in TRIGGERS:
            raise ValueError(f"target.trigger must be one of {TRIGGERS}, got {self.trigger!r}")


@dataclass(frozen=True, slots=True)
class TypingConfig:
    pause_s: float
    late_look_s: float
    look_s: float
    fresh_s: float
    settle_hold_s: float
    hold_max_s: float
    preview: bool
    preview_port: int
    preview_border_px: int


@dataclass(frozen=True, slots=True)
class HighlightConfig:
    dim_inactive: bool


@dataclass(frozen=True, slots=True)
class X11Config:
    focus_method: str


@dataclass(frozen=True, slots=True)
class MockGazeConfig:
    rate_hz: float
    noise_cm: float
    px_per_cm: float
    delay_s: float
    conf: float


@dataclass(frozen=True, slots=True)
class AppConfig:
    udp: UdpConfig
    decision: DecisionConfig
    target: TargetConfig
    typing: TypingConfig
    highlight: HighlightConfig
    x11: X11Config
    mock_gaze: MockGazeConfig


def load_config(path: Path | str = DEFAULT_PATH) -> AppConfig:
    return load_dataclass(AppConfig, path)
