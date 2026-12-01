import math
import time
import threading
from typing import Callable

from config import (
    TRACKING_P_GAIN, TRACKING_DEAD_ZONE, TRACKING_FPS,
    SERVO_X_MIN_ANGLE, SERVO_X_MAX_ANGLE,
    SCAN_SPEED, SCAN_Y_ANGLE, TRACKING_AIM_HEIGHT, TRACKING_DEAD_ZONE_BOX,
)
from tracking.detector import make_detector

# Per-frame tracking states, reported to the UI overlay
LOCKED = 'locked'        # target detected this frame
SEARCHING = 'searching'  # target lost, holding position until the scan starts
SCANNING = 'scanning'    # sweeping X looking for a target


def _normalize(box, w: int, h: int) -> list[float]:
    """(x, y, w, h) in pixels to fractions of the frame, so clients can draw at any display size."""
    x, y, bw, bh = box
    return [round(x / w, 4), round(y / h, 4), round(bw / w, 4), round(bh / h, 4)]


class Tracker:
    def __init__(self, camera, turret, on_update=None,
                 boresight: Callable[[], tuple[float, float]] = lambda: (0.5, 0.5)):
        """on_update(payload) is called from the tracking thread after every processed frame.
        boresight() gives the 0..1 point in the view where darts land; the tracker
        steers the aim point there instead of to the frame center."""
        self._camera = camera
        self._turret = turret
        self._on_update = on_update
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
        self._thread = threading.Thread(target=self._track_loop, args=(stop,), daemon=True)
        self._thread.start()
        print("[Tracker] Started")

    def stop(self):
        with self._lock:
            if self._stop is not None:
                self._stop.set()
        print("[Tracker] Stopped")

    def is_active(self):
        with self._lock:
            return self._stop is not None and not self._stop.is_set()

    def _track_loop(self, stop: threading.Event) -> None:
        interval = 1.0 / TRACKING_FPS

        scan_dir = 1  # 1 = sweeping toward max, -1 = toward min
        last_aim = None  # (x, y) of the previous lock, to stay on the same person
        last_seq = None  # camera frame last processed
        frame_count = 0
        miss_count = 0
        SCAN_AFTER_MISSES = 30  # start scanning after this many consecutive misses
        STICKY_MISSES = 5       # missed frames after which the last target no longer counts

        # Set Y to scan height on start
        self._turret.servo_y.set_angle(SCAN_Y_ANGLE)

        while not stop.is_set():
            start = time.time()

            # Only new frames: re-detecting a frozen frame would let the sentry's
            # hold time run out on one picture
            frame, seq = self._camera.get_frame_seq()
            if frame is None or seq == last_seq:
                stop.wait(0.01)
                continue
            last_seq = seq

            detections = self._detector.detect(frame)
            # Detection is slow (~200ms on Pi); don't move servos if stopped meanwhile
            if stop.is_set():
                break
            detect_time = time.time() - start
            frame_count += 1

            # Steer toward the boresight point in pixels of this frame (not config
            # sizes: the camera may not honor them, and dev mode's view is smaller)
            frame_h, frame_w = frame.shape[:2]
            bs_x, bs_y = self._boresight()
            center_x = frame_w * bs_x
            center_y = frame_h * bs_y
            target = None
            aim = None

            if frame_count % 10 == 1:
                print(f"[Tracker] Frame {frame_count}: {len(detections)} detection(s), took {detect_time:.3f}s")

            if detections:
                state = LOCKED
                miss_count_before = miss_count
                miss_count = 0
                print(f"[Tracker] Detected {len(detections)} target(s)")
                # Stay on the person locked last frame (nearest aim point) so the
                # turret doesn't flip between people; otherwise take the largest
                # (closest). The detector reorders boxes every frame.
                if last_aim is not None and miss_count_before <= STICKY_MISSES:
                    target = min(detections, key=lambda d: math.hypot(
                        d[0] + d[2] / 2 - last_aim[0], d[1] + d[3] * TRACKING_AIM_HEIGHT - last_aim[1]))
                else:
                    target = max(detections, key=lambda d: d[2] * d[3])
                bx, by, bw, bh = target

                # Aim at center mass, not the head: this fires darts at people
                det_cx = bx + bw / 2
                det_cy = by + bh * TRACKING_AIM_HEIGHT
                aim = last_aim = (det_cx, det_cy)

                # Pixel error from frame center, signed so err * gain moves toward the
                # target: lower X angle pans right, lower Y angle tilts up. Y used to be
                # negated like X and ran away from targets (Pi log 2026-11-26: Y climbed
                # 110 to 143 deg while err_y grew 92 to 185 px; reproduced in dev sim).
                err_x = -(det_cx - center_x)
                err_y = det_cy - center_y

                # Dead zone, shrunk for small targets: a fixed 20 px let the turret
                # settle off a distant person entirely, and the sentry never fired
                if abs(err_x) < min(TRACKING_DEAD_ZONE, bw * TRACKING_DEAD_ZONE_BOX):
                    err_x = 0
                if abs(err_y) < min(TRACKING_DEAD_ZONE, bh * TRACKING_DEAD_ZONE_BOX):
                    err_y = 0

                if err_x != 0 or err_y != 0:
                    cur_x, cur_y = self._turret.get_angles()
                    new_x = cur_x + err_x * TRACKING_P_GAIN
                    new_y = cur_y + err_y * TRACKING_P_GAIN
                    print(f"[Tracker] err=({err_x:.0f},{err_y:.0f}) angle ({cur_x:.1f},{cur_y:.1f})->({new_x:.1f},{new_y:.1f})")
                    self._turret.set_angles(new_x, new_y)
            else:
                miss_count += 1
                state = SCANNING if miss_count >= SCAN_AFTER_MISSES else SEARCHING
                if state == SCANNING:
                    # Scan back and forth, keep current Y
                    cur_x, cur_y = self._turret.get_angles()
                    new_x = cur_x + SCAN_SPEED * scan_dir

                    # Reverse direction at limits
                    if new_x >= SERVO_X_MAX_ANGLE:
                        new_x = SERVO_X_MAX_ANGLE
                        scan_dir = -1
                    elif new_x <= SERVO_X_MIN_ANGLE:
                        new_x = SERVO_X_MIN_ANGLE
                        scan_dir = 1

                    # Gradually return Y to scan height
                    if abs(cur_y - SCAN_Y_ANGLE) > 1:
                        new_y = cur_y + (1 if SCAN_Y_ANGLE > cur_y else -1)
                    else:
                        new_y = SCAN_Y_ANGLE

                    self._turret.set_angles(new_x, new_y)

            if self._on_update is not None:
                self._on_update({
                    'state': state,
                    'boxes': [_normalize(d, frame_w, frame_h) for d in detections],
                    'target': _normalize(target, frame_w, frame_h) if target else None,
                    'aim': [round(aim[0] / frame_w, 4), round(aim[1] / frame_h, 4)] if aim else None,
                    'detect_ms': round(detect_time * 1000),
                })

            elapsed = time.time() - start
            if elapsed < interval:
                stop.wait(interval - elapsed)
