import time
import threading
import cv2

STALE_AFTER = 1.0      # s without a good frame before get_frame() reports no camera
REOPEN_AFTER = 3.0     # s of failed reads before reopening the device

from config import (
    CAMERA_INDEX, CAMERA_WIDTH, CAMERA_HEIGHT, CAMERA_FPS,
    JPEG_QUALITY, STREAM_FPS_CAP,
)


class Camera:
    def __init__(self):
        self._cap = None
        self._frame = None
        self._lock = threading.Lock()
        self._running = False
        self._frame_at = 0.0
        self._seq = 0  # bumps per captured frame, so consumers can skip repeats

    def _open(self) -> None:
        self._cap = cv2.VideoCapture(CAMERA_INDEX)
        self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
        self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
        self._cap.set(cv2.CAP_PROP_FPS, CAMERA_FPS)

    def start(self):
        self._open()
        self._running = True

        t = threading.Thread(target=self._capture_loop, daemon=True)
        t.start()
        print(f"[Camera] Started (index={CAMERA_INDEX}, {CAMERA_WIDTH}x{CAMERA_HEIGHT})")

    def _capture_loop(self):
        failing_since = None
        while self._running:
            success, frame = self._cap.read()
            if success:
                failing_since = None
                with self._lock:
                    self._frame = frame
                    self._frame_at = time.monotonic()
                    self._seq += 1
                continue
            # A failed read returns at once, so without a sleep this spun a core.
            # Keep going: an unplugged USB camera needs reopening to come back.
            now = time.monotonic()
            if failing_since is None:
                failing_since = now
                print("[Camera] Read failed")
            elif now - failing_since > REOPEN_AFTER:
                print("[Camera] Reopening")
                self._cap.release()
                self._open()
                failing_since = now
            time.sleep(0.1)

    def get_frame_seq(self):
        """(copy of the latest frame, its sequence number), or (None, seq) if
        there's no recent frame.

        A stale frame is worse than none: the stream looked live and the tracker
        kept correcting toward a target that wasn't there any more.
        """
        with self._lock:
            if self._frame is not None and time.monotonic() - self._frame_at < STALE_AFTER:
                return self._frame.copy(), self._seq
            return None, self._seq

    def get_frame(self):
        """Copy of the latest frame, or None if there's no recent one."""
        return self.get_frame_seq()[0]

    def generate_mjpeg(self):
        """Yield MJPEG frames with quality control and FPS cap."""
        interval = 1.0 / STREAM_FPS_CAP
        encode_params = [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY]

        while self._running:
            start = time.time()
            frame = self.get_frame()
            if frame is not None:
                _, jpeg = cv2.imencode('.jpg', frame, encode_params)
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' +
                       jpeg.tobytes() + b'\r\n\r\n')

            elapsed = time.time() - start
            if elapsed < interval:
                time.sleep(interval - elapsed)

    def stop(self):
        self._running = False
        if self._cap is not None:
            self._cap.release()
