"""More than one face: pause while it is unclear whose gaze it is."""

import logging

import numpy as np

from app.config import DecisionConfig
from app.decision import DwellDecider
from gaze.features import Face, face_size, primary_face, user_unclear
from gaze.main import UserPause, build_message
from tests.test_features import make_face


def face_of_size(scale: float) -> Face:
    """A synthetic face scaled about the image origin: pupil distance times `scale`."""
    f = make_face()
    return Face(f.points * scale, f.blendshapes, f.matrix)


def test_second_face_matters_only_when_about_as_close() -> None:
    user = face_of_size(1.0)
    assert not user_unclear([user], 0.6)
    assert user_unclear([user, face_of_size(0.9)], 0.6)  # a colleague leaning in
    assert not user_unclear([user, face_of_size(0.4)], 0.6)  # someone far behind, a photo
    assert user_unclear([face_of_size(0.3), user, face_of_size(0.7)], 0.6)  # order does not matter
    assert primary_face([face_of_size(0.4), user]) is user
    assert face_size(face_of_size(2.0)) == 2 * face_size(user)


def test_pause_holds_after_the_second_face_leaves(caplog) -> None:
    caplog.set_level(logging.INFO)
    p = UserPause(hold_s=0.5)
    assert p.update(0.0, unclear=False) is False
    assert p.update(1.0, unclear=True) is True
    assert p.update(1.1, unclear=False) is True  # MediaPipe missed the face for a frame
    assert p.update(1.2, unclear=True) is True
    assert p.update(1.6, unclear=False) is True
    assert p.update(1.75, unclear=False) is False  # 0.55 s after the last unclear frame
    texts = [r.getMessage() for r in caplog.records]
    assert sum("gaze paused" in t for t in texts) == 1  # logged once, not per frame
    assert sum("gaze resumed" in t for t in texts) == 1


def test_paused_message_never_moves_focus(tmp_path) -> None:
    from gaze.calibration import load, save
    from gaze.config import load_config
    from gaze.models import train_predictor
    from tests.test_gaze_main import vector_with_pitch
    from tests.test_models import fake_session

    rec = load(save(fake_session(), load_config(), "n", out_dir=tmp_path))
    predictor, _ = train_predictor(rec, "threshold", "head", 0.5, softness=2.0)
    vector = vector_with_pitch(-22.0)  # clearly screen 0
    msg = build_message(1.0, 2, vector, False, predictor, 0.55, None, paused=True)
    assert msg.face and msg.users == 2 and msg.screen is None and msg.conf == 0.0
    assert not DwellDecider(DecisionConfig(0.4, 0.8, 0.6, 0.5)).usable(msg)
    normal = build_message(1.0, 2, vector, False, predictor, 0.55, None, paused=False)
    assert normal.screen == 0  # a far-away second face alone does not pause
    assert np.isclose(normal.conf, 1.0, atol=0.05)
