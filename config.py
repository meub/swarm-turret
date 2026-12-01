import os

ROOT = os.path.dirname(os.path.abspath(__file__))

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

# --- Detector ---
# "ssd" is MobileNet-SSD through OpenCV DNN (49 ms/frame on the Pi 5, finds people
# HOG misses); "hog" is the old detector (104 ms). Get the model with
# scripts/get_model.sh; without it the tracker falls back to HOG.
DETECTOR = "ssd"
SSD_MODEL_DIR = os.path.join(ROOT, "models")
SSD_CONFIDENCE = 0.5           # min person confidence (0..1)

# --- Tracking ---
TRACKING_P_GAIN = 0.03
TRACKING_DEAD_ZONE = 20        # pixels from center to ignore
TRACKING_DEAD_ZONE_BOX = 0.15   # ...but never wider than this fraction of the target box, so far (small)
                               # targets settle inside the sentry's box test (keep < SENTRY_BOX_MARGIN)
TRACKING_AIM_HEIGHT = 0.45     # aim point down the person's box (0 = top). Center mass, not the head: it fires darts at people
TRACKING_FPS = 10
TRACKING_DOWNSCALE_WIDTH = 480
TRACKING_DOWNSCALE_HEIGHT = 360

# --- Scan (patrol when no target) ---
SCAN_SPEED = 0.5               # degrees per frame while scanning
SCAN_Y_ANGLE = 110             # fixed Y angle during scan

# --- Safety ---
# The server boots disarmed; fire commands are ignored until someone arms it.
ARM_TIMEOUT = 300              # s without human input before auto-disarm (0 = never). Sentry shots don't count
MAGAZINE_SIZE = 10             # darts per reload; the UI counts down from this

# --- Sentry (auto-fire while tracking) ---
SENTRY_HOLD = 0.4              # s the boresight must stay on the target before firing
SENTRY_COOLDOWN = 1.5          # s between sentry shots
SENTRY_BOX_MARGIN = 0.2        # fraction of the target box trimmed per side; boresight must be inside what's left
SENTRY_MAX_GAP = 0.5           # s between tracker frames after which the hold starts over (camera stalled)

# --- Boresight ---
# Where darts actually land, as a 0..1 point in the camera view (the barrel sits
# off the camera axis). Set from the UI; saved here, not in git.
BORESIGHT_FILE = os.path.join(ROOT, "calibration.json")
BORESIGHT_MAX_OFFSET = 0.35    # sanity limit from center, as a fraction of the view

# --- Server ---
# Dev mode serves the laptop webcam, so keep it on this machine unless asked
SERVER_HOST = os.environ.get("SWARM_HOST", "127.0.0.1" if DEV_MODE else "0.0.0.0")
# Override with SWARM_PORT for dev on macOS, where AirPlay Receiver holds port 5000
SERVER_PORT = int(os.environ.get("SWARM_PORT", "5000"))
TELEMETRY_HZ = 15              # turret position broadcasts to the UI (only sent when it changes)
