"""eval.window_accuracy replays recordings through the real window mode."""

import sys

from gaze.calibration import save
from gaze.config import load_config
from tests.test_models import fake_session


def test_eval_runs_and_reports_every_layout(tmp_path, monkeypatch, caplog) -> None:
    from eval import window_accuracy

    cfg = load_config()
    paths = [
        save(fake_session(yaw_per_x=-30.0, seed=s), cfg, f"r{s}", out_dir=tmp_path) for s in (0, 1)
    ]
    monkeypatch.setattr(sys, "argv", ["window_accuracy", *map(str, paths)])
    caplog.set_level("INFO")
    window_accuracy.main()
    text = caplog.text
    for name in window_accuracy.LAYOUTS:
        assert name in text
    assert "old calibration" in text and "(2 pairs" in text


def test_side_by_side_is_easy_for_a_clean_head_turn(tmp_path) -> None:
    """Synthetic user who turns the head with the column: side by side is near perfect."""
    from collections import Counter

    from app.config import load_config as load_app_config
    from eval.window_accuracy import LAYOUTS, replay, screens_and_windows
    from gaze.calibration import load
    from gaze.models import build_dataset, make_point_ridge, point_leave_one_point_out

    rec = load(save(fake_session(yaw_per_x=-30.0), load_config(), "r", out_dir=tmp_path))
    data = build_dataset([rec], ("pitch", "yaw"), 0.5)
    pred = point_leave_one_point_out(data, make_point_ridge)
    screens, windows = screens_and_windows(rec, LAYOUTS["2 side by side"])
    frames, points = replay(data, pred, screens, windows, 100, load_app_config().decision)
    assert isinstance(points, Counter) and points["wrong"] == 0
    assert points["right"] >= 0.9 * sum(points.values())
