"""Calibration save/load and the screen models, on synthetic faces."""

import dataclasses

import numpy as np
import pytest

from gaze.calibration import load, save
from gaze.config import load_config
from gaze.features import FEATURE_NAMES, RIGHT_EYE, Face
from gaze.models import (
    ThresholdClassifier,
    build_dataset,
    leave_one_point_out,
    make_logreg,
)
from gaze.session import Sample, SessionResult
from gaze.targets import Target, build_timeline
from tests.test_features import make_face, rotation

STACKED = [("HDMI-A-1", 0, 0, 1920, 1080), ("eDP-1", 0, 1080, 1920, 1080)]
SIDE_BY_SIDE = [("DP-0", 0, 0, 1920, 1080), ("DP-2", 1920, 0, 1920, 1080)]


def fake_session(
    pitch_by_screen=(-20.0, -5.0),
    noise=1.0,
    seed=0,
    yaw_by_screen=(0.0, 0.0),
    screens=STACKED,
    yaw_per_x=0.0,
    only=None,
) -> SessionResult:
    """Two screens, 5x3 points (whatever the configured grid), 30 Hz; pitch (and yaw) depend
    on the screen, pitch on the row.

    yaw_per_x > 0 also turns the head with the point's column (for the point model)."""
    cfg = load_config()
    grid = dataclasses.replace(cfg.calibration, grid_cols=5, grid_rows=3)  # not the default
    timeline = build_timeline([0, 1], grid, start=1000.0, only=only)
    rng = np.random.default_rng(seed)
    samples = []
    t = 1000.0
    while t < timeline[-1].end:
        target = next((s for s in timeline if s.start <= t < s.end), None)
        face = make_face()
        if isinstance(target, Target):
            pitch = pitch_by_screen[target.screen] + 6 * (target.y - 0.5) + rng.normal(0, noise)
            yaw = yaw_by_screen[target.screen] + yaw_per_x * (target.x - 0.5)
            yaw += rng.normal(0, noise)
            face = Face(face.points, {"eyeBlinkLeft": 0.0}, rotation(pitch, yaw, 0))
        samples.append(Sample(t, face, 1))
        t += 1 / 30
    return SessionResult(timeline, samples, True, screens)


def test_save_load_roundtrip(tmp_path) -> None:
    cfg = load_config()
    path = save(fake_session(), cfg, "normal", out_dir=tmp_path)
    rec = load(path)
    assert rec.condition == "normal"
    n = 2 * 15 * round(cfg.calibration.record_s * 30)
    assert abs(len(rec.t) - n) <= 30  # frame boundaries may add or drop one per point
    assert set(rec.screen) == {0, 1} and set(rec.point) == set(range(1, 16))
    face = rec.face(0)
    assert face is not None and face.points[RIGHT_EYE[2]] == pytest.approx((500.0, 300.0))
    assert rec.meta["screens"][1]["name"] == "eDP-1"


def test_save_refuses_to_overwrite(tmp_path) -> None:
    cfg = load_config()
    session = fake_session()
    save(session, cfg, "normal", out_dir=tmp_path)
    with pytest.raises(FileExistsError):
        save(session, cfg, "normal", out_dir=tmp_path)


def test_dataset_groups_and_rows(tmp_path) -> None:
    rec = load(save(fake_session(), load_config(), "normal", out_dir=tmp_path))
    data = build_dataset([rec], ("pitch",), blink_threshold=0.5)
    assert len(np.unique(data.group)) == 30  # 2 screens x 15 points
    assert set(data.row) == {0, 1, 2}
    assert data.x.shape == (len(data.screen), 1)


def test_threshold_classifier() -> None:
    x = np.array([[-20.0], [-18.0], [-6.0], [-4.0]])
    y = np.array([0, 0, 1, 1])
    m = ThresholdClassifier().fit(x, y)
    assert list(m.predict(np.array([[-25.0], [-12.5 - 0.1], [0.0]]))) == [0, 0, 1]
    assert -18 < m.threshold_ < -6


def test_lopo_separable_and_not(tmp_path) -> None:
    good = load(save(fake_session(noise=1.0), load_config(), "a", out_dir=tmp_path))
    data = build_dataset([good], ("pitch",), 0.5)
    assert np.mean(leave_one_point_out(data, make_logreg) == data.screen) > 0.99

    same = load(save(fake_session((-10.0, -10.0)), load_config(), "b", out_dir=tmp_path))
    data = build_dataset([same], ("pitch",), 0.5)
    assert np.mean(leave_one_point_out(data, ThresholdClassifier) == data.screen) < 0.75


def test_feature_names_cover_sets() -> None:
    from gaze.models import FEATURE_SETS

    for names in FEATURE_SETS.values():
        assert all(n in FEATURE_NAMES for n in names)


def test_lopo_refuses_one_sided_data(tmp_path) -> None:
    session = fake_session()
    session.samples[:] = [
        s
        for s in session.samples
        if not any(
            isinstance(st, Target) and st.screen == 1 and st.start <= s.t < st.end
            for st in session.timeline
        )
    ]
    rec = load(save(session, load_config(), "one", out_dir=tmp_path))
    data = build_dataset([rec], ("pitch",), 0.5)
    with pytest.raises(ValueError, match="screen"):
        leave_one_point_out(data, make_logreg)


def drop_faces(session, screen=None, points=None):
    """Remove the face from samples recorded on a screen (optionally only some points)."""
    for i, sample in enumerate(session.samples):
        target = next(
            (
                st
                for st in session.timeline
                if isinstance(st, Target) and st.start <= sample.t < st.end
            ),
            None,
        )
        if target and target.screen == screen and (points is None or target.number in points):
            session.samples[i] = Sample(sample.t, None, 0)
    return session


def quality_of(session, tmp_path, name):
    from gaze.calibration import record_quality

    cfg = load_config()
    return record_quality(save(session, cfg, name, out_dir=tmp_path), cfg)


def test_quality_good(tmp_path) -> None:
    q = quality_of(fake_session(), tmp_path, "good")
    assert q.verdict == "good" and q.accuracy > 0.95
    assert load(next(tmp_path.iterdir())).meta["quality"]["verdict"] == "good"  # stored


def test_quality_weak_when_screens_look_alike(tmp_path) -> None:
    q = quality_of(fake_session((-10.0, -9.0), noise=3.0), tmp_path, "weak")
    assert q.verdict == "weak" and "too alike" in q.message


def test_quality_unusable_without_face_on_a_screen(tmp_path) -> None:
    q = quality_of(drop_faces(fake_session(), screen=1), tmp_path, "noface")
    assert q.verdict == "unusable" and q.accuracy is None
    assert "0 of 15 points on screen 1 (eDP-1)" in q.message


def test_quality_hint_when_face_often_missing(tmp_path) -> None:
    session = drop_faces(fake_session(), screen=0, points=set(range(1, 10)))
    q = quality_of(session, tmp_path, "dim")
    assert "check the light" in q.message


def side_by_side(**kw) -> SessionResult:
    """The user's setup: the head turns left and right, the pitch stays the same."""
    return fake_session((-10.0, -10.0), yaw_by_screen=(30.0, 0.0), screens=SIDE_BY_SIDE, **kw)


def test_threshold_feature_follows_layout() -> None:
    from gaze.models import threshold_feature

    def meta(layout):
        return [dict(zip(("name", "x", "y", "w", "h"), s, strict=True)) for s in layout]

    assert threshold_feature("auto", meta(STACKED)) == "pitch"
    assert threshold_feature("auto", meta(SIDE_BY_SIDE)) == "yaw"
    assert threshold_feature("auto", meta(STACKED[:1])) == "pitch"
    assert threshold_feature("yaw", meta(STACKED)) == "yaw"  # forced
    assert threshold_feature("pitch", meta(SIDE_BY_SIDE)) == "pitch"
    with pytest.raises(ValueError, match="threshold_feature"):
        threshold_feature("roll", meta(STACKED))


def test_side_by_side_is_good_with_auto_and_weak_on_pitch(tmp_path) -> None:
    from gaze.calibration import record_quality

    cfg = load_config()
    path = save(side_by_side(), cfg, "lr", out_dir=tmp_path)
    q = record_quality(path, cfg)  # threshold_feature: auto -> yaw
    assert q.verdict == "good" and q.model == "threshold(yaw)"

    from gaze.models import assess

    rec = load(path)
    forced = assess(rec, "threshold", "head", 0.5, cfg.calibration.good_accuracy, "pitch")
    assert forced.verdict == "weak" and forced.model == "threshold(pitch)"


def test_stacked_still_uses_pitch(tmp_path) -> None:
    q = quality_of(fake_session(), tmp_path, "stacked")
    assert q.verdict == "good" and q.model == "threshold(pitch)"


def test_train_predictor_uses_yaw_for_side_by_side(tmp_path) -> None:
    from gaze.models import train_predictor

    rec = load(save(side_by_side(), load_config(), "lr", out_dir=tmp_path))
    predictor, _ = train_predictor(rec, "threshold", "head", 0.5, 2.0)
    assert predictor.names == ("yaw",)
    vector = np.zeros(len(FEATURE_NAMES))
    vector[FEATURE_NAMES.index("yaw")] = 30.0
    assert predictor.predict(vector)[0] == 0  # turned left = screen 0
    vector[FEATURE_NAMES.index("yaw")] = 0.0
    assert predictor.predict(vector)[0] == 1


def test_point_model_follows_the_head(tmp_path) -> None:
    from gaze.models import (
        build_dataset,
        make_point_ridge,
        point_error_px,
        point_leave_one_point_out,
        train_point_predictor,
    )

    rec = load(save(fake_session(yaw_per_x=-30.0), load_config(), "pt", out_dir=tmp_path))
    data = build_dataset([rec], ("pitch", "yaw"), 0.5)
    assert data.target.shape == (len(data.screen), 2)
    sizes = np.tile([1920.0, 1080.0], (len(data.screen), 1))
    err = point_error_px(point_leave_one_point_out(data, make_point_ridge), data.target, sizes)
    assert np.median(err) < 150  # the centre would be ~650 px off

    point = train_point_predictor(rec, "head", 0.5, alpha=1.0)
    assert sorted(point.models) == [0, 1]
    left, right = np.zeros(len(FEATURE_NAMES)), np.zeros(len(FEATURE_NAMES))
    left[FEATURE_NAMES.index("pitch")] = right[FEATURE_NAMES.index("pitch")] = -5.0
    left[FEATURE_NAMES.index("yaw")], right[FEATURE_NAMES.index("yaw")] = 15.0, -15.0
    assert point.predict(left, 1)[0] < 0.2 and point.predict(right, 1)[0] > 0.8
    far = right.copy()
    far[FEATURE_NAMES.index("yaw")] = -90.0
    assert point.predict(far, 1)[0] == 1.0  # clipped to the screen
    assert point.predict(left, 7) == (0.5, 0.5)  # no model for that screen


def test_point_model_rejects_unknown_feature_set(tmp_path) -> None:
    from gaze.models import train_point_predictor

    rec = load(save(fake_session(), load_config(), "pt", out_dir=tmp_path))
    with pytest.raises(ValueError, match="feature set"):
        train_point_predictor(rec, "nose", 0.5, alpha=1.0)


QUICK = [1, 5, 8, 11, 15]


def test_quick_recalibration_corrects_a_shifted_posture(tmp_path) -> None:
    """The user sits differently today: every head angle is 4 degrees lower."""
    from gaze.models import HEAD, build_dataset, point_error_px, train_point_predictor, with_quick

    cfg = load_config()
    base = load(save(fake_session(yaw_per_x=-30.0), cfg, "base", out_dir=tmp_path))
    today = (-24.0, -9.0)
    quick = load(
        save(fake_session(today, yaw_per_x=-30.0, only=QUICK, seed=1), cfg, "q", out_dir=tmp_path)
    )
    test = load(save(fake_session(today, yaw_per_x=-30.0, seed=2), cfg, "t", out_dir=tmp_path))

    a = build_dataset([base], ("pitch", "yaw"), 0.5)
    b = build_dataset([quick], ("pitch", "yaw"), 0.5)
    both = with_quick(a, b)
    for s in (0, 1):  # per screen, the quick samples weigh about as much as the base ones
        n_base, n_quick = np.sum(a.screen == s), np.sum(both.screen == s) - np.sum(a.screen == s)
        assert abs(n_quick - n_base) <= np.sum(b.screen == s) / 2
    assert not set(both.group[len(a.screen) :]) & set(a.group)  # quick points are their own units
    lopsided = with_quick(a, _drop(b, (b.screen == 1) & (b.group % 100 != 8)))  # screen 1: 1 point
    for s in (0, 1):
        n_base = np.sum(a.screen == s)
        n_quick = np.sum(lopsided.screen == s) - n_base
        assert abs(n_quick - n_base) <= np.sum(b.screen == s) / 2

    data = build_dataset([test], HEAD, 0.5)
    sizes = np.tile([1920.0, 1080.0], (len(data.screen), 1))

    def error(point) -> float:
        pred = np.empty_like(data.target)
        for s, model in point.models.items():
            on = data.screen == s
            pred[on] = model.predict(data.x[on])
        return float(np.median(point_error_px(pred, data.target, sizes)))

    old = train_point_predictor(base, "head", 0.5, alpha=1.0)
    corrected = train_point_predictor(base, "head", 0.5, alpha=1.0, quick=quick)
    assert error(corrected) < 0.6 * error(old)


def test_quick_quality_and_listing(tmp_path) -> None:
    from gaze.calibration import list_recordings, record_quick_quality

    cfg = load_config()
    base = save(fake_session(yaw_per_x=-30.0), cfg, "normal", out_dir=tmp_path)
    session = fake_session((-24.0, -9.0), yaw_per_x=-30.0, only=QUICK, seed=1)
    extra = {"quick": True, "base": base.name}
    quick = save(session, cfg, "normalq", out_dir=tmp_path, extra_meta=extra)
    q = record_quick_quality(quick, base, cfg)
    assert q.verdict == "good" and "off by about" in q.message
    assert load(quick).meta["quality"]["verdict"] == "good"
    assert list_recordings(tmp_path) == [base]  # evaluation tools see full recordings only
    assert sorted(list_recordings(tmp_path, quick=True)) == sorted([base, quick])

    blind = drop_faces(fake_session(only=QUICK, seed=3), screen=1)
    lost = save(blind, cfg, "normalq2", out_dir=tmp_path, extra_meta=extra)
    assert record_quick_quality(lost, base, cfg).verdict == "unusable"


def _drop(d, mask):
    from gaze.models import _take

    return _take(d, ~mask)


def test_every_screen_model_learns_two_screens(tmp_path) -> None:
    """Every model the evaluation compares fits and tells clearly separated screens apart."""
    from gaze.models import MODELS

    rec = load(save(fake_session(), load_config(), "m", out_dir=tmp_path))
    for name, (factory, fixed) in MODELS.items():
        names = fixed or ("pitch", "yaw", "roll")
        if name == "threshold(yaw)":
            continue  # stacked screens: yaw does not separate them, by design
        data = build_dataset([rec], names, 0.5)
        pred = factory().fit(data.x, data.screen).predict(data.x)
        assert np.mean(pred == data.screen) > 0.95, name
