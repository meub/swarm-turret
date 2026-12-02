import logging
import time
import threading
from typing import Callable

from config import TRACKING_FPS, TRACKING_LATENCY, SCAN_Y_ANGLE
from tracking.detector import make_detector
from tracking.steering import Steering

# Per-frame lines are DEBUG (SWARM_LOG=DEBUG): two lines a frame was 70,000
# journal lines for every hour of tracking
log = logging.getLogger('swarm.tracker')


def _normalize(box, w: int, h: int) -> list[float]:
    """(x, y, w, h) in pixels to fractions of the frame, so clients can draw at any display size."""
    x, y, bw, bh = box
    return [round(x / w, 4), round(y / h, 4), round(bw / w, 4), round(bh / h, 4)]


class Tracker:
    def __init__(self, camera, turret, on_update=None,
                 boresight: Callable[[], tuple[float, float]] = lambda: (0.5, 0.5),
                 on_fault: Callable[[], None] | None = None):
        """on_update(payload) is called from the tracking thread after every processed frame.
        boresight() gives the 0..1 point in the view where darts land; the tracker
        steers the aim point there instead of to the frame center.
        on_fault() is called from the tracking thread if the loop dies of an
        error, after the tracker has marked itself stopped."""
        self._camera = camera
        self._turret = turret
        self._on_update = on_update
        self._on_fault = on_fault
        self._boresight = boresight
        self._detector = make_detector()
        # Stop event of the live run; None or set means inactive. Each start()
        # makes a fresh Event so a quick stop/start can't revive the old loop
        # (a shared flag left two loops driving the servos).
        self._stop = None
        self._thread = None
        self._lock = threading.Lock()

    def start(self):
        with self._lock:
            if self._stop is not None and not self._stop.is_set():
                return
            old = self._thread
        if old is not None and old.is_alive():
            # A stop then start within one detection left two threads sharing
            # one cv2.dnn net, which isn't thread-safe. The old loop exits right
            # after its current detection.
            old.join(timeout=2.0)
        with self._lock:
            if self._stop is not None and not self._stop.is_set():
                return
            stop = self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(stop,), daemon=True)
        self._thread.start()
        log.info("[Tracker] Started")

    def stop(self):
        with self._lock:
            if self._stop is not None:
                self._stop.set()
        log.info("[Tracker] Stopped")

    def is_active(self):
        with self._lock:
            return self._stop is not None and not self._stop.is_set()

    def _run(self, stop: threading.Event) -> None:
        try:
            self._track_loop(stop)
        except Exception:
            # An error used to end this thread with is_active() still true: the
            # UI said Auto-track and manual aim stayed locked out while nothing
            # moved. Mark this run stopped and tell the app.
            stop.set()
            log.exception("[Tracker] Stopped after an error")
            if self._on_fault is not None:
                self._on_fault()

    def _track_loop(self, stop: threading.Event) -> None:
        interval = 1.0 / TRACKING_FPS

        steering = Steering()  # fresh per run: who it follows, miss count, scan direction
        last_seq = None  # camera frame last processed
        last_frame_at = None
        frame_count = 0

        # Set Y to scan height on start
        self._turret.servo_y.set_angle(SCAN_Y_ANGLE)

        while not stop.is_set():
            start = time.time()

            # Only new frames: re-detecting a frozen frame would let the sentry's
            # hold time run out on one picture
            frame, seq, frame_at = self._camera.get_frame_seq()
            if frame is None or seq == last_seq:
                stop.wait(0.01)
                continue
            last_seq = seq
            dt = frame_at - last_frame_at if last_frame_at is not None else interval
            last_frame_at = frame_at

            detections = self._detector.detect(frame)
            # Detection is slow (~200ms on Pi); don't move servos if stopped meanwhile
            if stop.is_set():
                break
            detect_time = time.time() - start
            frame_count += 1

            # This frame's size, not the config's: the camera may not honor the
            # requested size, and dev mode's view is smaller
            frame_h, frame_w = frame.shape[:2]

            if frame_count % 10 == 1:
                log.debug("[Tracker] Frame %d: %d detection(s), took %.3fs", frame_count, len(detections), detect_time)
            if detections:
                log.debug("[Tracker] Detected %d target(s)", len(detections))

            # Where the servos were when this frame was taken, not where they
            # are now: since then they've moved toward the last command, and
            # adding this frame's error to that applies part of it twice (which
            # is what capped the usable gain)
            cur_x, cur_y = self._turret.angles_at(frame_at - TRACKING_LATENCY)
            step = steering.update(detections, frame_w, frame_h, self._boresight(), (cur_x, cur_y), dt)
            if step.angles is not None:
                new_x, new_y = step.angles
                if step.err is not None:
                    log.debug("[Tracker] err=(%.0f,%.0f) angle (%.1f,%.1f)->(%.1f,%.1f)",
                              step.err[0], step.err[1], cur_x, cur_y, new_x, new_y)
                self._turret.set_angles(new_x, new_y)

            if self._on_update is not None:
                self._on_update({
                    'state': step.state,
                    'boxes': [_normalize(d, frame_w, frame_h) for d in detections],
                    'target': _normalize(step.target, frame_w, frame_h) if step.target else None,
                    'aim': [round(step.aim[0] / frame_w, 4), round(step.aim[1] / frame_h, 4)] if step.aim else None,
                    'detect_ms': round(detect_time * 1000),
                })

            elapsed = time.time() - start
            if elapsed < interval:
                stop.wait(interval - elapsed)
