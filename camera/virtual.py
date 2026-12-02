from config import (
    CAMERA_HFOV_DEG, VIRTUAL_VIEW_FRACTION, TRACKING_LATENCY,
    SERVO_X_MIN_ANGLE, SERVO_X_MAX_ANGLE,
    SERVO_Y_MIN_ANGLE, SERVO_Y_MAX_ANGLE,
)
from camera.capture import Camera

X_MID = (SERVO_X_MIN_ANGLE + SERVO_X_MAX_ANGLE) / 2
Y_MID = (SERVO_Y_MIN_ANGLE + SERVO_Y_MAX_ANGLE) / 2


class VirtualPanTiltCamera(Camera):
    """Dev-mode stand-in for a camera that rides on the turret.

    A laptop webcam can't move, so dev-mode tracking used to run open loop: the
    error never shrank and the angles pinned at their limits. This crops a window
    out of each webcam frame and slides it with the virtual servo angles, so the
    stream and the tracker both see the view move when the turret moves.

    The window moves CAMERA_HFOV_DEG / window-width pixels per degree, like a real
    camera would. It stops at the frame edge, so with VIRTUAL_VIEW_FRACTION = 0.5
    and a 60° FOV only about ±30° of pan is visible; past that the view holds still.

    Directions follow desktop WASD: D (lower X angle) pans right and W (lower Y
    angle) tilts up.
    """

    def __init__(self, turret):
        super().__init__()
        self._turret = turret

    def get_frame_seq(self):
        # Overriding this (not get_frame) crops for both the stream and the tracker
        frame, seq, at = super().get_frame_seq()
        if frame is None:
            return None, seq, None
        h, w = frame.shape[:2]
        view_w, view_h = int(w * VIRTUAL_VIEW_FRACTION), int(h * VIRTUAL_VIEW_FRACTION)
        px_per_deg = view_w / CAMERA_HFOV_DEG
        # A real camera's frame shows where the turret pointed a moment before it
        # arrived. Model the same delay, so dev mode exercises the tracker's
        # latency compensation instead of flattering it.
        x_angle, y_angle = self._turret.angles_at(at - TRACKING_LATENCY)

        x0 = (w - view_w) / 2 - (x_angle - X_MID) * px_per_deg
        y0 = (h - view_h) / 2 + (y_angle - Y_MID) * px_per_deg
        x0 = int(max(0, min(w - view_w, x0)))
        y0 = int(max(0, min(h - view_h, y0)))
        return frame[y0:y0 + view_h, x0:x0 + view_w], seq, at
