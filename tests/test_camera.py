import queue
import threading
import time
from typing import Iterator

import pytest

pytest.importorskip('cv2')

import numpy as np

import camera.capture as capture_mod
from camera.capture import Camera

PART_HEADER = b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'


class Rig:
    """A Camera on a fake capture device that delivers a frame when the test says so."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        frames: queue.Queue = queue.Queue()
        self._frames = frames
        self.encodes = 0
        real_imencode = capture_mod.cv2.imencode

        class FakeCapture:
            def __init__(self, index: int) -> None:
                pass

            def set(self, prop: int, value: float) -> bool:
                return True

            def read(self) -> tuple[bool, np.ndarray]:
                return True, frames.get()

            def release(self) -> None:
                pass

        def counting_imencode(*args, **kwargs):
            self.encodes += 1
            return real_imencode(*args, **kwargs)

        monkeypatch.setattr(capture_mod.cv2, 'VideoCapture', FakeCapture)
        monkeypatch.setattr(capture_mod.cv2, 'imencode', counting_imencode)
        self.camera = Camera()
        self.camera.start()

    def frame(self, shade: int) -> None:
        """Deliver one camera frame and wait until the capture thread has it."""
        seq = self.camera.get_frame_seq()[1]
        self._frames.put(np.full((48, 64, 3), shade, np.uint8))
        deadline = time.monotonic() + 2
        while self.camera.get_frame_seq()[1] == seq and time.monotonic() < deadline:
            time.sleep(0.005)

    def close(self) -> None:
        self.camera.stop()
        self._frames.put(np.zeros((48, 64, 3), np.uint8))  # wake the capture thread so it can exit


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    r = Rig(monkeypatch)
    yield r
    r.close()


def test_a_frame_is_encoded_once_however_many_viewers_ask(rig: Rig) -> None:
    assert rig.camera.get_jpeg()[0] is None  # nothing captured yet
    rig.frame(10)
    first = rig.camera.get_jpeg()
    assert first[0] is not None
    assert rig.camera.get_jpeg() == first and rig.camera.get_jpeg() == first
    assert rig.encodes == 1  # it was one encode per viewer per frame

    rig.frame(200)
    second = rig.camera.get_jpeg()
    assert second[1] == first[1] + 1 and second[0] != first[0]
    assert rig.encodes == 2


def test_the_stream_sends_each_frame_once(rig: Rig) -> None:
    stream = rig.camera.generate_mjpeg()
    rig.frame(10)
    part = next(stream)
    assert part.startswith(PART_HEADER)

    got: list[bytes] = []
    waiting = threading.Thread(target=lambda: got.append(next(stream)), daemon=True)
    waiting.start()
    waiting.join(0.3)
    assert not got  # no new frame: it used to send the same one again every 50 ms

    rig.frame(200)
    waiting.join(2)
    assert got and got[0].startswith(PART_HEADER) and got[0] != part
