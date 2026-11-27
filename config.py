import os

# Dev mode — set SWARM_DEV=1 to stub hardware and use laptop webcam
DEV_MODE = os.environ.get("SWARM_DEV", "0") == "1"

# --- Servo pins ---
SERVO_X_PIN = 12
SERVO_Y_PIN = 14
TRIGGER_PIN = 13

# --- Servo ranges ---
SERVO_X_MIN_ANGLE = 40
SERVO_X_MAX_ANGLE = 180
SERVO_X_INVERTED = True

SERVO_Y_MIN_ANGLE = 0
SERVO_Y_MAX_ANGLE = 180
SERVO_Y_INVERTED = True

# --- Servo motion (smoothing) ---
# Every aim command sets a target; a motion loop eases the servos there. Lower
# SERVO_ACCEL for less barrel shake on starts and stops, at the cost of snappiness.
SERVO_MAX_SPEED = 150          # deg/s
SERVO_ACCEL = 600              # deg/s^2
SERVO_SMOOTHING = 0.12         # s; moving-average window that rounds the speed ramps into an S-curve.
                               # Longer = gentler starts/stops, more lag (adds window/2)
SERVO_MOTION_HZ = 50           # matches the PCA9685's 50 Hz pulse rate; faster writes do nothing

# --- Trigger timing ---
TRIGGER_FIRE_DURATION = 0.3    # seconds servo held at fire angle
TRIGGER_FIRE_ANGLE = 100
TRIGGER_RESET_ANGLE = 0
TRIGGER_DEBOUNCE = 0.2         # seconds after reset before the next fire is accepted

# --- Camera ---
CAMERA_INDEX = 0
CAMERA_WIDTH = 640
CAMERA_HEIGHT = 480
CAMERA_FPS = 30
JPEG_QUALITY = 70
STREAM_FPS_CAP = 20
CAMERA_HFOV_DEG = 60           # approx. horizontal field of view; sets px-per-degree for the dev-mode virtual view

# --- Dev mode virtual pan/tilt ---
VIRTUAL_VIEW_FRACTION = 0.5    # moving view size as a fraction of the webcam frame (rest is travel room)

# --- Tracking ---
TRACKING_P_GAIN = 0.03
TRACKING_DEAD_ZONE = 20        # pixels from center to ignore
TRACKING_FPS = 10
TRACKING_DOWNSCALE_WIDTH = 480
TRACKING_DOWNSCALE_HEIGHT = 360

# --- Scan (patrol when no target) ---
SCAN_SPEED = 0.5               # degrees per frame while scanning
SCAN_Y_ANGLE = 110             # fixed Y angle during scan

# --- Server ---
SERVER_HOST = "0.0.0.0"
# Override with SWARM_PORT for dev on macOS, where AirPlay Receiver holds port 5000
SERVER_PORT = int(os.environ.get("SWARM_PORT", "5000"))
TELEMETRY_HZ = 15              # turret position broadcasts to the UI (only sent when it changes)
