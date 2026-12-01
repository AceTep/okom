"""eval.point_accuracy must skip recordings it cannot use instead of crashing."""

import sys

from gaze.calibration import load, save
from gaze.config import load_config
from tests.test_models import drop_faces, fake_session


def test_eval_skips_recording_without_face_on_a_screen(tmp_path, monkeypatch, caplog) -> None:
    from eval import point_accuracy

    cfg = load_config()
    good = save(fake_session(yaw_per_x=-30.0), cfg, "a", out_dir=tmp_path)
    good2 = save(fake_session(yaw_per_x=-30.0, seed=1), cfg, "b", out_dir=tmp_path)
    bad = save(drop_faces(fake_session(), screen=1), cfg, "c", out_dir=tmp_path)
    problem = point_accuracy.coverage_problem(load(bad), cfg.features.blink_threshold)
    assert problem is not None and "screen 1 (eDP-1)" in problem

    monkeypatch.setattr(sys, "argv", ["point_accuracy", str(good), str(bad), str(good2)])
    caplog.set_level("INFO")
    point_accuracy.main()  # used to raise in the cross-recording part
    text = caplog.text
    assert "cannot evaluate" in text and "train on one recording" in text
    assert "(2 pairs" in text  # good <-> good2 only
