import math
import threading
from collections import deque

from config import SERVO_MAX_SPEED, SERVO_ACCEL, SERVO_SMOOTHING, SERVO_MOTION_HZ


class Servo:
    def __init__(self, kit, pin, min_angle, max_angle, inverted=False):
        self._kit = kit
        self._pin = pin
        self._min_angle = min_angle
        self._max_angle = max_angle
        self._inverted = inverted
        self._lock = threading.Lock()
        # set_angle only moves the target; step() walks _angle there under a speed
        # and acceleration limit. Commanding the target directly made the servo
        # slam to full speed and stop dead, which shook the barrel and camera.
        self._angle = None    # last angle written to the servo
        self._target = None
        self._plan = None     # trapezoidal-profile position, before smoothing
        self._velocity = 0.0  # deg/s of _plan, signed
        # Moving average over the planned path. The trapezoid switches
        # acceleration on and off instantly; averaging ramps it instead (an
        # S-curve), so starts and stops don't jolt the belt-driven barrel into
        # ringing. It can't overshoot and ends exactly on target; costs window/2 lag.
        self._recent = deque(maxlen=max(1, round(SERVO_SMOOTHING * SERVO_MOTION_HZ)))
        self._released = False
        # Command the home position so the stored angle matches the hardware.
        # Before, _angle claimed the midpoint while the servo sat wherever it was.
        self.set_angle((min_angle + max_angle) / 2)

    def map_input(self, value):
        """Map normalized input (-1..1) to servo angle range."""
        if self._inverted:
            value = -value
        normalized = (value + 1) / 2  # -1..1 → 0..1
        return normalized * (self._max_angle - self._min_angle) + self._min_angle

    def angle_to_input(self, angle: float) -> float:
        """Inverse of map_input: servo angle back to normalized -1..1."""
        normalized = (angle - self._min_angle) / (self._max_angle - self._min_angle)
        value = normalized * 2 - 1
        return -value if self._inverted else value

    def set_from_input(self, value):
        """Map normalized -1..1 input and set angle."""
        angle = self.map_input(value)
        self.set_angle(angle)

    def set_angle(self, angle):
        """Aim at an absolute angle, clamped to range. step() gets it there smoothly."""
        angle = max(self._min_angle, min(self._max_angle, angle))
        with self._lock:
            self._target = angle
            if self._angle is None:
                # First command (homing at boot): the real position is unknown, so jump
                self._plan = angle
                self._recent.extend([angle] * self._recent.maxlen)
                self._write(angle)

    def step(self, dt: float) -> None:
        """Advance one motion tick: trapezoidal plan toward the target, then smoothing."""
        with self._lock:
            if self._released or self._plan is None:
                return
            if self._plan == self._target and self._angle == self._target:
                return  # settled; don't spam the I2C bus
            self._advance_plan(dt)
            self._recent.append(self._plan)
            if all(p == self._plan for p in self._recent):
                new = self._plan  # exact, not a float average
            else:
                new = sum(self._recent) / len(self._recent)
            if new != self._angle:
                self._write(new)

    def _advance_plan(self, dt: float) -> None:
        """Trapezoidal velocity profile: move _plan toward _target. Caller holds the lock."""
        dist = self._target - self._plan
        if dist == 0 and self._velocity == 0:
            return
        # Fastest speed that can still brake to a stop at the target, losing
        # SERVO_ACCEL * dt per tick. The continuous sqrt(2*a*d) runs ahead of
        # 20 ms ticks and ended every move with a 30 deg/s one-tick stop.
        a_dt = SERVO_ACCEL * dt
        brake_speed = math.sqrt(a_dt * a_dt / 4 + 2 * SERVO_ACCEL * abs(dist)) - a_dt / 2
        want = math.copysign(min(SERVO_MAX_SPEED, brake_speed), dist)
        dv = max(-SERVO_ACCEL * dt, min(SERVO_ACCEL * dt, want - self._velocity))
        self._velocity += dv
        new = self._plan + self._velocity * dt
        # Arrive exactly instead of orbiting the target
        if (dist > 0 and new >= self._target) or (dist < 0 and new <= self._target) or abs(dist) < 0.05:
            new = self._target
            self._velocity = 0.0
        self._plan = new

    def _write(self, angle: float) -> None:
        if self._kit is not None:
            self._kit.servo[self._pin].angle = angle
        # Recorded only after the write lands. Recording first made a failed
        # last write of a move look settled, so step() never sent it again.
        self._angle = angle

    def get_angle(self):
        """Where the servo is now (lags the target while moving)."""
        with self._lock:
            return self._angle

    def get_target(self) -> float:
        with self._lock:
            return self._target

    def get_input(self) -> float:
        """Current target as normalized -1..1 input."""
        return self.angle_to_input(self.get_target())

    def release(self) -> None:
        """Stop sending pulses so the servo goes limp.

        The PCA9685 keeps pulsing after the process exits, which leaves servos
        holding (and buzzing) indefinitely unless pulses are cut.
        """
        with self._lock:
            self._released = True  # stop step() from re-energizing it
            if self._kit is not None:
                self._kit.servo[self._pin].angle = None
