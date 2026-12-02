import logging
import threading
import time
from collections import deque

from config import (
    DEV_MODE, SERVO_MOTION_HZ, CAMERA_HFOV_DEG,
    SERVO_X_PIN, SERVO_Y_PIN, TRIGGER_PIN,
    SERVO_X_MIN_ANGLE, SERVO_X_MAX_ANGLE, SERVO_X_INVERTED,
    SERVO_Y_MIN_ANGLE, SERVO_Y_MAX_ANGLE, SERVO_Y_INVERTED,
)
from turret.servo import Servo
from turret.trigger import Trigger

log = logging.getLogger('swarm.turret')

POSE_HISTORY = 1.0   # s of servo positions kept for angles_at()
LATE_WARN = 0.005    # s; a motion tick later than this (a quarter of a tick) gets reported
LATE_REPORT = 10.0   # s between motion loop timing reports


class TurretController:
    def __init__(self):
        kit = None
        if not DEV_MODE:
            try:
                from adafruit_servokit import ServoKit
                kit = ServoKit(channels=16)
            except Exception as e:
                # Running as a stub on the Pi printed "HARDWARE mode", counted
                # phantom shots and looked fine. Fail so systemd shows it.
                raise RuntimeError(f"Could not init ServoKit: {e}") from e

        self.servo_x = Servo(kit, SERVO_X_PIN,
                             SERVO_X_MIN_ANGLE, SERVO_X_MAX_ANGLE,
                             inverted=SERVO_X_INVERTED)
        self.servo_y = Servo(kit, SERVO_Y_PIN,
                             SERVO_Y_MIN_ANGLE, SERVO_Y_MAX_ANGLE,
                             inverted=SERVO_Y_INVERTED)
        self.trigger = Trigger(kit, TRIGGER_PIN)

        self._x_mid = (SERVO_X_MIN_ANGLE + SERVO_X_MAX_ANGLE) / 2
        self._y_mid = (SERVO_Y_MIN_ANGLE + SERVO_Y_MAX_ANGLE) / 2
        # (time.monotonic(), x_angle, y_angle) for every motion tick
        self._poses: deque[tuple[float, float, float]] = deque(maxlen=round(POSE_HISTORY * SERVO_MOTION_HZ))
        self._poses_lock = threading.Lock()
        self._record_pose(time.monotonic())
        self._motion_stop = threading.Event()
        threading.Thread(target=self._motion_loop, daemon=True).start()

        mode = "DEV" if DEV_MODE else "HARDWARE"
        print(f"[Turret] Initialized in {mode} mode")

    def set_position(self, x, y):
        """Set position from websocket -1..1 input."""
        self.servo_x.set_from_input(x)
        self.servo_y.set_from_input(y)

    def _motion_loop(self) -> None:
        dt = 1.0 / SERVO_MOTION_HZ
        errors = 0
        worst_late, report_at = 0.0, time.monotonic() + LATE_REPORT
        # Ticks run against the clock. Sleeping a full dt after each tick's work
        # ran the loop below SERVO_MOTION_HZ while step() still assumed dt, so
        # every move came out slower than configured.
        next_tick = time.monotonic() + dt
        while not self._motion_stop.wait(max(0.0, next_tick - time.monotonic())):
            now = time.monotonic()
            worst_late = max(worst_late, now - next_tick)
            next_tick += dt
            if next_tick < now:
                next_tick = now + dt  # a tick or more behind: carry on from here, don't burst to catch up
            # One I2C error used to end this thread: the process stayed up and the
            # turret silently ignored every aim command until a restart
            try:
                self.servo_x.step(dt)
                self.servo_y.step(dt)
                errors = 0
            except OSError as e:
                errors += 1
                if errors == 1 or errors % 250 == 0:  # first, then every ~5 s
                    print(f"[Turret] Servo write failed ({errors}x): {e}")
            self._record_pose(now)
            if now >= report_at:
                # Late ticks mean something (the detector's threads, most likely)
                # is starving this loop, and motion gets uneven
                log.log(logging.INFO if worst_late > LATE_WARN else logging.DEBUG,
                        "[Turret] Motion loop: worst tick %.1f ms late in the last %.0f s",
                        worst_late * 1000, LATE_REPORT)
                worst_late, report_at = 0.0, now + LATE_REPORT

    def _record_pose(self, now: float) -> None:
        x, y = self.get_angles()
        with self._poses_lock:
            self._poses.append((now, x, y))

    def angles_at(self, t: float) -> tuple[float, float]:
        """Where the servos were at time t (time.monotonic()), from the last
        POSE_HISTORY seconds. Earlier than that gives the oldest pose kept."""
        with self._poses_lock:
            for at, x, y in reversed(self._poses):
                if at <= t:
                    return x, y
            return self._poses[0][1:]

    def aim_at(self, fx: float, fy: float, aspect: float) -> None:
        """Turn so the point at (fx, fy), as 0..1 fractions of the camera view, ends up centered.

        aspect is frame height / width, for the vertical field of view. Accuracy
        depends on CAMERA_HFOV_DEG matching the real lens. Directions: lower X pans
        right, lower Y tilts up (same model as WASD and the tracker).
        """
        hfov = CAMERA_HFOV_DEG
        vfov = CAMERA_HFOV_DEG * aspect
        # Offset from where the servos are now: the clicked image shows the live
        # pose. Offsetting from the target made a double-click (or a click mid-move)
        # turn twice as far.
        x, y = self.get_angles()
        self.set_angles(x - (fx - 0.5) * hfov, y + (fy - 0.5) * vfov)

    def telemetry(self) -> dict:
        """Snapshot for the UI. target and actual are -1..1 input (actual trails target
        while the motion loop eases there); pan/tilt are live degrees from center,
        right and up positive."""
        ax, ay = self.get_angles()
        return {
            'target': [round(v, 4) for v in self.get_position()],
            'actual': [round(self.servo_x.angle_to_input(ax), 4), round(self.servo_y.angle_to_input(ay), 4)],
            'pan': round(self._x_mid - ax, 1),
            'tilt': round(self._y_mid - ay, 1),
        }

    def set_angles(self, x_angle, y_angle):
        """Set absolute angles (used by tracker)."""
        self.servo_x.set_angle(x_angle)
        self.servo_y.set_angle(y_angle)

    def get_angles(self):
        """Return current (x_angle, y_angle)."""
        return self.servo_x.get_angle(), self.servo_y.get_angle()

    def get_position(self) -> tuple[float, float]:
        """Return the target position as websocket -1..1 input (inverse of set_position)."""
        return self.servo_x.get_input(), self.servo_y.get_input()

    def fire(self) -> bool:
        return self.trigger.fire()

    def release(self) -> None:
        """Make the turret safe for shutdown: finish any shot, then cut all pulses."""
        self._motion_stop.set()
        self.trigger.release()
        self.servo_x.release()
        self.servo_y.release()
