"""Per-frame steering for the tracker: which person to follow and where to point.

Pure logic (no camera, servos, threads or OpenCV), so target choice and the
direction signs can be tested off the hardware. Everything is in seconds and
degrees, not frames and pixels, so it behaves the same at any frame rate or
resolution.
"""
import math
from typing import NamedTuple

from config import (
    TRACKING_SMOOTHING, TRACKING_DEAD_ZONE, TRACKING_DEAD_ZONE_BOX, TRACKING_AIM_HEIGHT,
    CAMERA_HFOV_DEG, SERVO_X_MIN_ANGLE, SERVO_X_MAX_ANGLE,
    SCAN_SPEED, SCAN_Y_SPEED, SCAN_Y_ANGLE,
)

# Per-frame tracking states, reported to the UI overlay
LOCKED = 'locked'        # target detected this frame
SEARCHING = 'searching'  # target lost, holding position until the scan starts
SCANNING = 'scanning'    # sweeping X looking for a target

SCAN_AFTER = 3.0     # s without a detection before the scan starts
STICKY_FOR = 0.6     # s without a detection after which the last target no longer counts
MAX_SCAN_GAP = 0.25  # s; the longest frame gap one scan step covers, so a camera stall isn't followed by a lunge

Box = tuple[int, int, int, int]  # x, y, w, h in pixels of the processed frame


class Step(NamedTuple):
    """What to do about one frame."""
    state: str
    target: Box | None                  # the person being followed
    aim: tuple[float, float] | None     # aim point on the target, in pixels
    err: tuple[float, float] | None     # signed pixel error after the dead zone (locked only)
    angles: tuple[float, float] | None  # servo angles to command, or None to hold still


class Steering:
    """Feed it each frame's detections; it says where to point.

    Holds what carries over between frames: the last aim point (to stay on the
    same person), the angles it is steering to, how long it's been since a
    detection (when to start scanning) and where the scan has got to.
    """

    def __init__(self) -> None:
        self._last_aim: tuple[float, float] | None = None
        self._command: tuple[float, float] | None = None  # angles last commanded for the current target
        self._since_lock = 0.0  # s since the last frame with a detection
        self._scan_dir = 1      # 1 = sweeping toward max, -1 = toward min
        self._scan_at: tuple[float, float] | None = None  # angles the sweep has reached; None when not scanning

    def update(self, detections: list[Box], frame_w: int, frame_h: int,
               boresight: tuple[float, float], pose: tuple[float, float], dt: float) -> Step:
        """One frame. boresight is the 0..1 point in the view where darts land;
        pose is the servos' (x_angle, y_angle) when the frame was taken; dt is
        the time since the previous frame, in seconds."""
        self._since_lock += dt
        if not detections:
            return self._no_target(pose, dt)

        gap, self._since_lock = self._since_lock, 0.0
        self._scan_at = None
        # Stay on the person locked last frame (nearest aim point) so the
        # turret doesn't flip between people; otherwise take the largest
        # (closest). The detector reorders boxes every frame.
        last_aim = self._last_aim
        if last_aim is not None and gap <= STICKY_FOR:
            target = min(detections, key=lambda d: math.hypot(
                d[0] + d[2] / 2 - last_aim[0], d[1] + d[3] * TRACKING_AIM_HEIGHT - last_aim[1]))
        else:
            target = max(detections, key=lambda d: d[2] * d[3])
            self._command = None  # a new target: steer from where the turret is
        bx, by, bw, bh = target

        # Aim at center mass, not the head: this fires darts at people
        det_cx = bx + bw / 2
        det_cy = by + bh * TRACKING_AIM_HEIGHT
        aim = self._last_aim = (det_cx, det_cy)

        # Pixel error from the boresight, signed so err * gain moves toward the
        # target: lower X angle pans right, lower Y angle tilts up. Y used to be
        # negated like X and ran away from targets (Pi log 2026-11-26: Y climbed
        # 110 to 143 deg while err_y grew 92 to 185 px; reproduced in dev sim).
        err_x = -(det_cx - frame_w * boresight[0])
        err_y = det_cy - frame_h * boresight[1]

        # Dead zone, shrunk for small targets: a fixed 20 px let the turret
        # settle off a distant person entirely, and the sentry never fired
        if abs(err_x) < min(TRACKING_DEAD_ZONE, bw * TRACKING_DEAD_ZONE_BOX):
            err_x = 0
        if abs(err_y) < min(TRACKING_DEAD_ZONE, bh * TRACKING_DEAD_ZONE_BOX):
            err_y = 0

        if err_x == 0 and err_y == 0:
            return Step(LOCKED, target, aim, (0, 0), None)

        # pose + the error in degrees is where the target is, in servo angles,
        # wherever the servos have got to since. Ease the command toward that
        # with time constant TRACKING_SMOOTHING, which averages out box jitter
        # and softens a wrong TRACKING_LATENCY or CAMERA_HFOV_DEG. The old rule,
        # latest pose + error * a degrees-per-pixel gain, applied part of each
        # error twice (the servos had moved on since the frame) and changed
        # strength with the frame width. Pixels are square, so the horizontal
        # scale serves both axes. An axis inside its dead zone keeps its command.
        deg_per_px = CAMERA_HFOV_DEG / frame_w
        k = 1 - math.exp(-dt / TRACKING_SMOOTHING)
        cmd_x, cmd_y = self._command or pose
        if err_x != 0:
            cmd_x += k * (pose[0] + err_x * deg_per_px - cmd_x)
        if err_y != 0:
            cmd_y += k * (pose[1] + err_y * deg_per_px - cmd_y)
        self._command = (cmd_x, cmd_y)
        return Step(LOCKED, target, aim, (err_x, err_y), self._command)

    def _no_target(self, pose: tuple[float, float], dt: float) -> Step:
        if self._since_lock < SCAN_AFTER:
            return Step(SEARCHING, None, None, None, None)

        # Sweep from where the turret is when the scan starts, then from our own
        # position. Stepping from the measured pose every frame made the sweep's
        # speed depend on how far the servos lag behind their commands.
        x, y = self._scan_at or pose
        dt = min(dt, MAX_SCAN_GAP)
        x += SCAN_SPEED * dt * self._scan_dir

        # Reverse direction at limits
        if x >= SERVO_X_MAX_ANGLE:
            x = SERVO_X_MAX_ANGLE
            self._scan_dir = -1
        elif x <= SERVO_X_MIN_ANGLE:
            x = SERVO_X_MIN_ANGLE
            self._scan_dir = 1

        # Ease Y back to scan height
        y_step = SCAN_Y_SPEED * dt
        y += max(-y_step, min(y_step, SCAN_Y_ANGLE - y))

        self._scan_at = (x, y)
        return Step(SCANNING, None, None, None, (x, y))
