"""Face prints: who is who with two faces. No camera, no ONNX model (a fake embedding)."""

import json

import numpy as np
import pytest

from gaze.config import load_config
from gaze.features import LEFT_EYE, RIGHT_EYE, Face, primary_face, user_unclear
from gaze.identity import (
    NOSE_TIP,
    FacePrintCollector,
    UserSelector,
    align_row,
    build_print,
    load_face_print,
    person_changed,
    save_face_print,
    similarity,
)
from tests.test_features import make_face

USER = np.array([1.0, 0.0])
OTHER = np.array([0.0, 1.0])
IMAGE = np.zeros((4, 4, 3), np.uint8)


def face_at(x: float, scale: float = 1.0) -> Face:
    """A face whose nose is at (x, 300) and whose pupil distance is 100 * scale."""
    f = make_face()
    pts = f.points * scale
    pts[NOSE_TIP] = (x, 300)
    return Face(pts, f.blendshapes, f.matrix)


class FakeEmbed:
    """The user's face has its nose at x < 1000, anyone else's at x >= 1000."""

    def __init__(self, tilt: float = 0.0) -> None:
        self.calls = 0
        self.tilt = tilt  # how much of USER leaks into the other face (ambiguity)

    def __call__(self, image, face: Face) -> np.ndarray:
        self.calls += 1
        if face.points[NOSE_TIP][0] < 1000:
            return USER
        v = OTHER + self.tilt * USER
        return v / np.linalg.norm(v)


def selector(embed, **over) -> UserSelector:
    cfg = load_config().users
    import dataclasses

    cfg = dataclasses.replace(cfg, recognize=True, **over)
    return UserSelector(cfg, embed, USER)


def test_align_row_orders_left_to_right() -> None:
    f = make_face()
    row = align_row(f)
    assert row.dtype == np.float32 and row.shape == (15,)
    pts = f.points
    assert row[4] < row[6]  # image-left eye first
    assert row[4] == pytest.approx(pts[RIGHT_EYE[2]][0])  # the image-left iris here
    # swap which index holds which eye: same row
    swapped = pts.copy()
    swapped[[RIGHT_EYE[2], LEFT_EYE[2]]] = swapped[[LEFT_EYE[2], RIGHT_EYE[2]]]
    assert np.array_equal(align_row(Face(swapped, {}, f.matrix)), row)
    assert row[0] == pts[:, 0].min() and row[2] == pytest.approx(np.ptp(pts[:, 0]))
    assert row[1] == pts[:, 1].min() and row[3] == pytest.approx(np.ptp(pts[:, 1]))
    assert row[14] == 1.0


def test_align_row_mouth_corners_sorted() -> None:
    f = make_face()
    pts = f.points.copy()
    pts[61], pts[291] = (700, 400), (600, 400)  # "wrong" way round
    row = align_row(Face(pts, {}, f.matrix))
    assert row[10] == 600 and row[12] == 700


def test_collector_needs_exactly_one_face_and_is_rate_limited() -> None:
    calls = []

    def embed(image, face):
        calls.append(1)
        return np.array([3.0, 4.0])

    c = FacePrintCollector(0.5, embed)
    assert c.samples() == [] and build_print([], 3) is None
    one, two = [face_at(0)], [face_at(0), face_at(500)]
    c.offer(0.0, IMAGE, [])
    c.offer(0.0, IMAGE, two)
    assert c.count == 0 and not calls
    c.offer(0.0, IMAGE, one)
    c.offer(0.2, IMAGE, one)  # too soon
    assert c.count == 1
    c.offer(0.6, IMAGE, one)
    assert [t for t, _ in c.samples()] == [0.0, 0.6]
    assert build_print([v for _, v in c.samples()], 3) == pytest.approx([0.6, 0.8])


def test_build_print_mean_is_renormalised_and_capped() -> None:
    p = build_print([np.array([1.0, 0.0]), np.array([0.0, 1.0])], 5)
    assert np.linalg.norm(p) == pytest.approx(1.0)
    assert p == pytest.approx([2**-0.5, 2**-0.5])
    many = [np.array([1.0, 0.0])] * 10 + [np.array([0.0, 1.0])] * 10
    capped = build_print(many, 2)  # evenly spread: first and last
    assert capped == pytest.approx([2**-0.5, 2**-0.5])


def test_enrolment_uses_only_samples_at_recorded_points() -> None:
    from gaze.session import enrolled_print
    from tests.test_models import fake_session

    res = fake_session()
    target = next(s for s in res.timeline if hasattr(s, "record_from"))
    inside = (target.record_from + target.end) / 2
    samples = [(res.timeline[0].start - 5.0, OTHER), (inside, USER), (target.end + 100, OTHER)]
    vec, n = enrolled_print(res, samples, 30)
    assert n == 1 and vec == pytest.approx(USER)
    assert enrolled_print(res, [(res.timeline[0].start - 5.0, OTHER)], 30) == (None, 0)


def test_recorder_enrolment_failure_is_swallowed() -> None:
    from gaze.session import _Recorder

    def boom(image, face):
        raise RuntimeError("model broke")

    rec = _Recorder.__new__(_Recorder)
    rec._collector = FacePrintCollector(0.0, boom)

    class Frame:
        t, image = 0.0, IMAGE

    rec._enrol(Frame(), [face_at(0)])  # must not raise
    assert rec.collector is None
    rec._enrol(Frame(), [face_at(0)])  # and stays off


def test_make_collector_without_model_is_none() -> None:
    import dataclasses

    from gaze.session import make_collector

    cfg = load_config()
    off = dataclasses.replace(cfg.users, recognize=False)
    assert make_collector(dataclasses.replace(cfg, users=off)) is None
    on = dataclasses.replace(cfg.users, recognize=True, recognizer_model="models/nope.onnx")
    assert make_collector(dataclasses.replace(cfg, users=on)) is None


def test_face_print_roundtrip(tmp_path) -> None:
    assert load_face_print(tmp_path) is None
    v = np.arange(128, dtype=np.float32) / 100
    save_face_print(tmp_path, v)
    out = load_face_print(tmp_path)
    assert out.dtype == np.float32 and out.shape == (128,)
    assert np.array_equal(out, v)
    assert similarity(USER, USER) == 1.0


def test_one_face_costs_nothing() -> None:
    e = FakeEmbed()
    sel = selector(e).select(0.0, IMAGE, [face_at(2000)])
    assert sel.face is not None and not sel.paused and e.calls == 0
    assert selector(e).select(0.0, IMAGE, []).face is None


def test_user_recognised_even_when_smaller() -> None:
    e = FakeEmbed()
    user, stranger = face_at(500, 0.8), face_at(2000, 1.0)  # equally close for the old rule
    assert user_unclear([user, stranger], load_config().users.other_face_ratio)
    sel = selector(e).select(0.0, IMAGE, [stranger, user])
    assert sel.face is user and not sel.paused and sel.recognised
    assert sel.similarities == pytest.approx((0.0, 1.0))


def test_ambiguous_falls_back_to_the_old_rule() -> None:
    e = FakeEmbed(tilt=5.0)  # the other face is also close to the print
    a, b = face_at(500, 1.0), face_at(2000, 1.0)
    sel = selector(e).select(0.0, IMAGE, [a, b])
    assert not sel.recognised and sel.paused  # equally close: paused, as before
    far = face_at(2000, 0.3)
    sel = selector(e).select(0.0, IMAGE, [far, a])
    assert not sel.recognised and not sel.paused and sel.face is primary_face([far, a])


def test_below_threshold_falls_back() -> None:
    e = FakeEmbed()
    s = selector(e)
    stranger1, stranger2 = face_at(2000, 1.0), face_at(3000, 0.9)  # neither is the user
    sel = s.select(0.0, IMAGE, [stranger1, stranger2])
    assert not sel.recognised and sel.paused and sel.face is stranger1


def test_follows_by_position_until_recheck() -> None:
    e = FakeEmbed()
    s = selector(e, recheck_s=0.3)
    stranger = face_at(2000)
    s.select(0.0, IMAGE, [face_at(500), stranger])
    assert e.calls == 2
    moved = face_at(530)
    sel = s.select(0.1, IMAGE, [stranger, moved])
    assert sel.face is moved and sel.recognised and not sel.paused
    assert e.calls == 2  # no new embedding
    s.select(0.5, IMAGE, [stranger, moved])  # recheck_s since the last recognition
    assert e.calls == 4


def test_newcomer_is_checked_at_the_next_recheck_only() -> None:
    e = FakeEmbed()
    s = selector(e, recheck_s=1.0)
    stranger, third = face_at(2000), face_at(3000)
    s.select(0.0, IMAGE, [face_at(500), stranger])
    sel = s.select(0.1, IMAGE, [face_at(500), stranger, third])
    assert e.calls == 2 and sel.recognised
    s.select(1.1, IMAGE, [face_at(500), stranger, third])
    assert e.calls == 5


def test_flicker_two_one_two_does_not_re_embed() -> None:
    e = FakeEmbed()
    s = selector(e, recheck_s=10.0)
    user, stranger = face_at(500, 0.8), face_at(2000)
    s.select(0.0, IMAGE, [user, stranger])
    sel = s.select(0.1, IMAGE, [user])  # MediaPipe missed the stranger
    assert sel.face is user and sel.recognised and not sel.paused
    sel = s.select(0.2, IMAGE, [user, stranger])
    assert sel.face is user and sel.recognised and e.calls == 2


def test_user_jumping_far_triggers_recognition_now() -> None:
    e = FakeEmbed()
    s = selector(e, recheck_s=10.0, follow_max_eye=1.0)
    stranger, third = face_at(2000), face_at(3000)
    s.select(0.0, IMAGE, [face_at(500), stranger])
    jumped = face_at(900)  # 400 px, 4 pupil distances away
    sel = s.select(0.3, IMAGE, [jumped, stranger, third])
    assert e.calls == 5 and sel.face is jumped and sel.recognised


def test_follow_distance_scales_with_face_size() -> None:
    e = FakeEmbed()
    s = selector(e, recheck_s=10.0, follow_max_eye=1.0)
    s.select(0.0, IMAGE, [face_at(500, 0.5), face_at(2000)])  # pupil distance 50 px
    near, far = face_at(540, 0.5), face_at(600, 0.5)  # 40 px vs 100 px away
    assert s.select(0.1, IMAGE, [near, face_at(2000)]).recognised
    assert e.calls == 2
    s.select(0.2, IMAGE, [far, face_at(2000)])
    assert e.calls == 4  # 60 px from the last nose = more than one pupil distance


def test_user_missing_leaves_no_unpaused_stranger_gaze() -> None:
    from gaze.main import UserPause

    cfg = load_config().users
    e = FakeEmbed()
    s = selector(e, recheck_s=10.0)
    pause = UserPause(cfg.hold_s)
    user, stranger = face_at(500, 0.8), face_at(2000, 1.0)  # about equally close
    sel = s.select(0.0, IMAGE, [user, stranger])
    assert not pause.update(0.0, sel.paused) and sel.face is user
    sel = s.select(0.033, IMAGE, [stranger])  # the user missed for a frame
    assert sel.face is stranger and pause.update(0.033, sel.paused)
    sel = s.select(0.066, IMAGE, [user, stranger])
    assert pause.update(0.066, sel.paused)  # still held
    sel = s.select(0.066 + cfg.hold_s + 0.1, IMAGE, [stranger])
    assert sel.face is stranger and not sel.paused  # a lone stranger, as before


def test_user_gone_for_longer_than_hold_forgets_the_nose() -> None:
    e = FakeEmbed()
    s = selector(e, recheck_s=10.0)
    s.select(0.0, IMAGE, [face_at(500), face_at(2000)])
    s.select(0.1, IMAGE, [])
    s.select(5.0, IMAGE, [])  # more than hold_s since the user was last seen
    sel = s.select(5.1, IMAGE, [face_at(2000)])
    assert not sel.paused and not sel.recognised  # nothing remembered: today's behaviour


def test_person_changed() -> None:
    f = face_at(500)
    nose = f.points[NOSE_TIP]
    assert person_changed(None, 0.0, f, 1.0)
    assert not person_changed(nose + (50, 0), 100.0, f, 1.0)
    assert person_changed(nose + (150, 0), 100.0, f, 1.0)


@pytest.mark.parametrize("scales", [(), (1.0,), (1.0, 0.9), (1.0, 0.3), (0.5, 1.0)])
def test_no_print_is_exactly_the_old_rule(scales) -> None:
    import dataclasses

    e = FakeEmbed()
    cfg = dataclasses.replace(load_config().users, recognize=True)
    s = UserSelector(cfg, e, None)  # recognition on, but no print
    faces = [face_at(500 + 700 * i, sc) for i, sc in enumerate(scales)]
    sel = s.select(0.0, IMAGE, faces)
    assert sel.face is primary_face(faces)
    assert sel.paused == user_unclear(faces, cfg.other_face_ratio)
    assert not sel.recognised and e.calls == 0


@pytest.mark.parametrize("scales", [(1.0, 0.9), (1.0, 0.3)])
def test_print_but_not_recognised_equals_the_old_rule(scales) -> None:
    e = FakeEmbed()
    cfg = load_config().users
    faces = [face_at(2000 + 700 * i, sc) for i, sc in enumerate(scales)]  # both strangers
    sel = selector(e).select(0.0, IMAGE, faces)
    assert e.calls == len(faces)
    assert sel.face is primary_face(faces) and not sel.recognised
    assert sel.paused == user_unclear(faces, cfg.other_face_ratio)


def test_probe_and_main_load_the_same_print(tmp_path) -> None:
    import types

    from gaze.main import find_face_print, load_user_print

    base = tmp_path / "base"
    quick = tmp_path / "quick"
    base.mkdir()
    quick.mkdir()
    rec = types.SimpleNamespace(path=base)
    qrec = types.SimpleNamespace(path=quick)
    assert find_face_print(rec, qrec) is None
    save_face_print(base, USER.astype(np.float32))
    vec, name = find_face_print(rec, qrec)
    assert name == "base" and vec == pytest.approx(USER)
    save_face_print(quick, OTHER.astype(np.float32))  # the quick one is newer
    vec, name = find_face_print(rec, qrec)
    assert name == "quick" and vec == pytest.approx(OTHER)
    import dataclasses

    cfg = load_config()
    off = dataclasses.replace(cfg, users=dataclasses.replace(cfg.users, recognize=False))
    assert load_user_print(off, rec, qrec) is None
    on = dataclasses.replace(cfg, users=dataclasses.replace(cfg.users, recognize=True))
    assert load_user_print(on, rec, qrec) == pytest.approx(OTHER)


def test_missing_print_warning_names_both(tmp_path, caplog) -> None:
    import dataclasses
    import types

    from gaze.main import load_user_print

    (tmp_path / "base").mkdir()
    (tmp_path / "quick").mkdir()
    cfg = load_config()
    on = dataclasses.replace(cfg, users=dataclasses.replace(cfg.users, recognize=True))
    rec = types.SimpleNamespace(path=tmp_path / "base")
    qrec = types.SimpleNamespace(path=tmp_path / "quick")
    assert load_user_print(on, rec, qrec) is None
    assert "base or quick" in caplog.text


def test_calibration_save_writes_face_print_only_when_present(tmp_path) -> None:
    from gaze.calibration import save
    from tests.test_models import fake_session

    cfg = load_config()
    plain = save(fake_session(), cfg, "normal", out_dir=tmp_path / "a")
    assert not (plain / "face_print.npy").exists()
    assert "face_print_samples" not in json.loads((plain / "meta.json").read_text())
    res = fake_session()
    res.face_print, res.face_print_samples = USER.astype(np.float32), 7
    with_print = save(res, cfg, "normal", out_dir=tmp_path / "b")
    assert load_face_print(with_print) == pytest.approx(USER)
    assert json.loads((with_print / "meta.json").read_text())["face_print_samples"] == 7


def test_sface_model_is_in_the_download_list() -> None:
    import re

    from scripts.download_models import MODELS

    entry = next(m for m in MODELS if m[0] == "face_recognition_sface_2021dec.onnx")
    assert re.fullmatch(r"[0-9a-f]{64}", entry[2])
    assert load_config().users.recognizer_model.endswith(entry[0])


def test_selection_log_ignores_flicker(caplog) -> None:
    import logging

    from gaze.identity import Selection
    from gaze.main import SelectionLog

    caplog.set_level(logging.INFO)
    lg = SelectionLog(hold_s=0.5)
    user = Selection(face_at(0), False, True, (0.8, 0.1))
    held = Selection(face_at(0), False, True)
    lg.update(0.0, 2, user)
    lg.update(0.1, 1, held)  # a flicker
    lg.update(0.2, 2, held)
    assert caplog.text.count("following the calibrated user") == 1
    lg.update(1.0, 1, held)
    lg.update(2.0, 1, held)  # gone for longer than hold_s
    lg.update(2.1, 2, user)
    assert caplog.text.count("following the calibrated user") == 2
    lg.update(2.2, 2, Selection(face_at(0), True, False, (0.1, 0.1)))
    lg.update(2.3, 2, Selection(face_at(0), False, False))
    assert "paused" in caplog.text and "largest face" in caplog.text
