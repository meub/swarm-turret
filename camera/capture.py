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
        self._new_frame = threading.Condition(self._lock)  # notified for every captured frame
        self._running = False
        self._frame_at = 0.0
        self._seq = 0  # bumps per captured frame, so consumers can skip repeats
        # The latest frame as a JPEG, encoded once however many viewers are streaming
        self._jpeg_lock = threading.Lock()
        self._jpeg = None
        self._jpeg_seq = None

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
                    self._new_frame.notify_all()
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
        """(copy of the latest frame, its sequence number, when it arrived as
        time.monotonic()), or (None, seq, None) if there's no recent frame.

        A stale frame is worse than none: the stream looked live and the tracker
        kept correcting toward a target that wasn't there any more.
        """
        with self._lock:
            if self._fresh():
                return self._frame.copy(), self._seq, self._frame_at
            return None, self._seq, None

    def _fresh(self) -> bool:
        """A frame newer than STALE_AFTER exists. Caller holds the lock."""
        return self._frame is not None and time.monotonic() - self._frame_at < STALE_AFTER

    def is_live(self) -> bool:
        """True while the camera is delivering frames."""
        with self._lock:
            return self._fresh()

    def get_frame(self):
        """Copy of the latest frame, or None if there's no recent one."""
        return self.get_frame_seq()[0]

    def get_jpeg(self) -> tuple[bytes | None, int]:
        """(the latest frame as a JPEG, its sequence number), or (None, seq) if
        there's no recent frame. Each frame is encoded once, not once per viewer."""
        with self._jpeg_lock:
            with self._lock:
                seq, fresh = self._seq, self._fresh()
            if not fresh:
                return None, seq
            if self._jpeg_seq != seq:
                frame, seq, _ = self.get_frame_seq()
                if frame is None:
                    return None, seq
                _, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
                self._jpeg, self._jpeg_seq = jpeg.tobytes(), seq
            return self._jpeg, self._jpeg_seq

    def generate_mjpeg(self):
        """Yield MJPEG parts: each new camera frame once, at most STREAM_FPS_CAP per second.

        It used to send whatever was latest on a timer, so in low light, when the
        camera slows down, a quarter of the stream was the same frame sent twice
        (measured on the Pi 2026-12-01: 49 repeats in 199 frames).
        """
        interval = 1.0 / STREAM_FPS_CAP
        last_seq = None

        while self._running:
            start = time.monotonic()
            with self._new_frame:
                # The timeout is only so a dead camera can't park this thread forever
                self._new_frame.wait_for(lambda: self._seq != last_seq, timeout=1.0)
            jpeg, seq = self.get_jpeg()
            if jpeg is not None and seq != last_seq:
                last_seq = seq
                # A viewer on a slow link blocks here, and the next pass picks up
                # the newest frame: frames are skipped, never queued in the app
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' +
                       jpeg + b'\r\n\r\n')

            elapsed = time.monotonic() - start
            if elapsed < interval:
                time.sleep(interval - elapsed)

    def stop(self):
        self._running = False
        if self._cap is not None:
            self._cap.release()
