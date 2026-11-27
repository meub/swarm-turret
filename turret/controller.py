import threading

from config import (
    DEV_MODE, SERVO_MOTION_HZ, CAMERA_HFOV_DEG,
    SERVO_X_PIN, SERVO_Y_PIN, TRIGGER_PIN,
    SERVO_X_MIN_ANGLE, SERVO_X_MAX_ANGLE, SERVO_X_INVERTED,
    SERVO_Y_MIN_ANGLE, SERVO_Y_MAX_ANGLE, SERVO_Y_INVERTED,
)
from turret.servo import Servo
from turret.trigger import Trigger


class TurretController:
    def __init__(self):
        kit = None
        if not DEV_MODE:
            try:
                from adafruit_servokit import ServoKit
                kit = ServoKit(channels=16)
            except Exception as e:
                print(f"[Turret] Could not init ServoKit: {e}")

        self.servo_x = Servo(kit, SERVO_X_PIN,
                             SERVO_X_MIN_ANGLE, SERVO_X_MAX_ANGLE,
                             inverted=SERVO_X_INVERTED)
        self.servo_y = Servo(kit, SERVO_Y_PIN,
                             SERVO_Y_MIN_ANGLE, SERVO_Y_MAX_ANGLE,
                             inverted=SERVO_Y_INVERTED)
        self.trigger = Trigger(kit, TRIGGER_PIN)

        self._x_mid = (SERVO_X_MIN_ANGLE + SERVO_X_MAX_ANGLE) / 2
        self._y_mid = (SERVO_Y_MIN_ANGLE + SERVO_Y_MAX_ANGLE) / 2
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
        while not self._motion_stop.wait(dt):
            self.servo_x.step(dt)
            self.servo_y.step(dt)

    def aim_at(self, fx: float, fy: float, aspect: float) -> None:
        """Turn so the point at (fx, fy), as 0..1 fractions of the camera view, ends up centered.

        aspect is frame height / width, for the vertical field of view. Accuracy
        depends on CAMERA_HFOV_DEG matching the real lens. Directions: lower X pans
        right, lower Y tilts up (same model as WASD and the tracker).
        """
        hfov = CAMERA_HFOV_DEG
        vfov = CAMERA_HFOV_DEG * aspect
        # Offset from the current target, so quick repeated clicks add up
        x, y = self.servo_x.get_target(), self.servo_y.get_target()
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
