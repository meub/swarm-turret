import threading
import time

import pytest

pytest.importorskip('cv2')  # tracking.tracker imports the detector, which needs OpenCV

import tracking.tracker as tracker_mod
from tracking.tracker import Tracker

W, H = 640, 480


class Frame:
    shape = (H, W, 3)


class FakeCamera:
    def __init__(self) -> None:
        self._seq = 0

    def get_frame_seq(self) -> tuple[Frame, int, float]:
        self._seq += 1  # every call is a new frame
        return Frame(), self._seq, time.monotonic()


class FakeTurret:
    def __init__(self) -> None:
        self.angles = (110.0, 90.0)
        self.servo_y = self  # the loop sets the scan height through servo_y.set_angle

    def set_angle(self, angle: float) -> None:
        self.angles = (self.angles[0], angle)

    def get_angles(self) -> tuple[float, float]:
        return self.angles

    def angles_at(self, t: float) -> tuple[float, float]:
        return self.angles

    def set_angles(self, x: float, y: float) -> None:
        self.angles = (x, y)


class FakeDetector:
    """Sees one person right of center. Raises on the first `failures` frames."""

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures

    def detect(self, frame: Frame) -> list[tuple[int, int, int, int]]:
        if self.failures > 0:
            self.failures -= 1
            raise RuntimeError('detector blew up')
        return [(400, 100, 100, 200)]


def use_detector(monkeypatch: pytest.MonkeyPatch, detector: FakeDetector) -> None:
    monkeypatch.setattr(tracker_mod, 'make_detector', lambda: detector)


def test_reports_each_frame_and_steers(monkeypatch: pytest.MonkeyPatch) -> None:
    use_detector(monkeypatch, FakeDetector())
    payloads: list[dict] = []
    seen = threading.Event()
    fault = threading.Event()
    turret = FakeTurret()

    def on_update(payload: dict) -> None:
        payloads.append(payload)
        seen.set()

    t = Tracker(FakeCamera(), turret, on_update=on_update, on_fault=fault.set)
    t.start()
    assert seen.wait(2)
    t.stop()
    assert not t.is_active() and not fault.is_set()

    p = payloads[0]
    assert p['state'] == 'locked'
    assert p['boxes'] == [[0.625, 0.2083, 0.1562, 0.4167]] and p['target'] == p['boxes'][0]
    assert p['aim'] == [0.7031, 0.3958]
    assert turret.angles[0] < 110.0  # person is right of center: lower X angle pans right


def test_detector_error_stops_tracking_and_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    use_detector(monkeypatch, FakeDetector(failures=1))
    fault = threading.Event()
    seen = threading.Event()
    t = Tracker(FakeCamera(), FakeTurret(), on_update=lambda p: seen.set(), on_fault=fault.set)
    t.start()
    assert fault.wait(2)
    # It used to stay "active" with a dead thread: manual aim locked out, nothing moving
    assert t.is_active() is False
    assert not seen.is_set()

    t.start()  # and it can be started again
    assert seen.wait(2) and t.is_active()
    t.stop()


def test_callback_error_stops_tracking_and_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    use_detector(monkeypatch, FakeDetector())
    fault = threading.Event()

    def on_update(payload: dict) -> None:
        raise OSError('emit failed')

    t = Tracker(FakeCamera(), FakeTurret(), on_update=on_update, on_fault=fault.set)
    t.start()
    assert fault.wait(2)
    assert t.is_active() is False
