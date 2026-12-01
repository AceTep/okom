"""One Euro filter, the threshold model's confidence and the outgoing message."""

import numpy as np
import pytest

from gaze.config import load_config
from gaze.features import FEATURE_NAMES
from gaze.main import build_message
from gaze.models import ScreenPredictor, ThresholdClassifier, threshold_proba, train_predictor
from gaze.smoothing import OneEuroFilter
from tests.test_models import fake_session

PITCH = FEATURE_NAMES.index("pitch")


def test_one_euro_removes_jitter_but_follows_steps() -> None:
    f = OneEuroFilter(min_cutoff_hz=1.0, beta=0.05, d_cutoff_hz=1.0)
    rng = np.random.default_rng(0)
    steady = [f(i / 30, np.array([10 + rng.normal(0, 1)]))[0] for i in range(60)]
    assert np.std(steady[30:]) < 0.5  # input std is 1.0
    after = [f(2 + i / 30, np.array([-10.0]))[0] for i in range(15)]  # 20-degree step
    assert after[-1] < -8  # caught up within half a second


def test_one_euro_restarts_after_gap() -> None:
    f = OneEuroFilter(1.0, 0.05, 1.0, reset_after_s=0.5)
    f(0.0, np.array([10.0]))
    assert f(2.0, np.array([-10.0]))[0] == pytest.approx(-10.0)


def test_threshold_confidence() -> None:
    m = ThresholdClassifier().fit(
        np.array([[-20.0], [-18.0], [-6.0], [-4.0]]), np.array([0, 0, 1, 1])
    )
    thr = m.threshold_
    p = threshold_proba(m, np.array([[thr], [thr - 10], [thr + 10]]), softness=2.0)
    assert p[0] == pytest.approx([0.5, 0.5])
    assert p[1][0] > 0.99 and p[2][1] > 0.99  # far below -> screen 0, far above -> screen 1


def vector_with_pitch(pitch: float) -> np.ndarray:
    v = np.zeros(len(FEATURE_NAMES))
    v[PITCH] = pitch
    return v


@pytest.fixture
def predictor(tmp_path) -> ScreenPredictor:
    from gaze.calibration import load, save

    rec = load(save(fake_session(), load_config(), "normal", out_dir=tmp_path))
    pred, _ = train_predictor(rec, "threshold", "head", 0.5, softness=2.0)
    return pred


def test_messages(predictor) -> None:
    up = build_message(1.0, 1, vector_with_pitch(-22.0), False, predictor, 0.55)
    down = build_message(1.0, 1, vector_with_pitch(-3.0), True, predictor, 0.55)
    thr = predictor.model.threshold_
    edge = build_message(1.0, 1, vector_with_pitch(thr), False, predictor, 0.55)
    none = build_message(1.0, 0, None, False, predictor, 0.55)
    assert (up.screen, down.screen) == (0, 1) and up.conf > 0.9
    assert down.blink is True
    assert edge.screen is None and edge.conf == pytest.approx(0.5)  # unsure on the threshold
    assert none.face is False and none.screen is None and none.conf == 0.0


def test_logreg_predictor(tmp_path) -> None:
    from gaze.calibration import load, save

    rec = load(save(fake_session(), load_config(), "normal", out_dir=tmp_path))
    pred, _ = train_predictor(rec, "logreg", "head", 0.5, softness=2.0)
    assert pred.predict(vector_with_pitch(-22.0))[0] == 0
    with pytest.raises(ValueError, match="feature set"):
        train_predictor(rec, "logreg", "nope", 0.5, 2.0)


class FixedPoint:
    """Stands in for PointPredictor: a fixed answer, and remembers the screen asked for."""

    def __init__(self) -> None:
        self.asked: list[int] = []

    def predict(self, vector, screen: int) -> tuple[float, float]:
        self.asked.append(screen)
        return 0.2, 0.9


def test_message_carries_point_only_when_screen_is_sure(predictor) -> None:
    point = FixedPoint()
    sure = build_message(1.0, 1, vector_with_pitch(-22.0), False, predictor, 0.55, point)
    assert (sure.screen, sure.x, sure.y) == (0, 0.2, 0.9) and point.asked == [0]
    edge = vector_with_pitch(predictor.model.threshold_)
    unsure = build_message(1.0, 1, edge, False, predictor, 0.55, point)
    assert unsure.screen is None and (unsure.x, unsure.y) == (0.5, 0.5)
    off = build_message(1.0, 1, vector_with_pitch(-22.0), False, predictor, 0.55, None)
    assert (off.x, off.y) == (0.5, 0.5)  # point.enabled: false


def test_sender_copies_every_message_to_each_port() -> None:
    import socket

    from gaze.sender import GazeSender
    from shared.protocol import GazeMessage

    listeners = []
    for _ in range(2):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        s.settimeout(2.0)
        listeners.append(s)
    unused = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    unused.bind(("127.0.0.1", 0))
    free_port = unused.getsockname()[1]
    unused.close()  # nobody listens there: must not break the others
    ports = [free_port] + [s.getsockname()[1] for s in listeners]
    sender = GazeSender("127.0.0.1", ports)
    msg = GazeMessage(t=1.0, face=True, users=1, screen=0, x=0.3, y=0.4, conf=0.9, blink=False)
    try:
        for _ in range(2):
            sender.send(msg)
        for s in listeners:
            assert GazeMessage.from_json(s.recv(1024)) == msg
            assert GazeMessage.from_json(s.recv(1024)) == msg
        assert sender.sent == 2
    finally:
        sender.close()
        for s in listeners:
            s.close()


class FlakySocket:
    """sendto fails for chosen ports, like an unreachable target."""

    def __init__(self, failing: set[int]) -> None:
        self.failing = failing
        self.delivered: list[int] = []

    def sendto(self, data: bytes, target: tuple[str, int]) -> None:
        if target[1] in self.failing:
            raise OSError("network unreachable")
        self.delivered.append(target[1])

    def close(self) -> None:
        pass


def test_sender_counts_and_warns_per_port(caplog) -> None:
    from gaze.sender import GazeSender
    from shared.protocol import GazeMessage

    msg = GazeMessage(t=1.0, face=True, users=1, screen=0, x=0.3, y=0.4, conf=0.9, blink=False)
    sender = GazeSender("127.0.0.1", [5555, 5556])
    sender._sock = FlakySocket({5556})
    sender.send(msg)
    sender._sock.failing = {5555, 5556}
    sender.send(msg)
    sender.send(msg)
    assert sender.sent == 1  # only the first message reached anything
    assert sender.failed == {5555: 2, 5556: 3}
    warned = [r.getMessage() for r in caplog.records if "cannot send" in r.getMessage()]
    assert len(warned) == 2 and ":5556" in warned[0] and ":5555" in warned[1]


def test_lids_stay_raw_after_a_blink() -> None:
    from gaze.main import _LIDS, smooth_features

    f = OneEuroFilter(1.0, 0.05, 1.0)
    open_eyes = np.zeros(len(FEATURE_NAMES))
    closed = open_eyes.copy()
    closed[_LIDS] = 1.0
    for i in range(10):
        smooth_features(f, i / 30, open_eyes)
    for i in range(10, 14):  # a blink of ~130 ms
        smooth_features(f, i / 30, closed)
    after = smooth_features(f, 14 / 30, open_eyes)
    assert list(after[_LIDS]) == [0.0, 0.0]  # not still "half closed" from the blink
