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
JPEG_QUALITY = 55              # was 70. The stream measured 4.2 Mbit/s on the Pi (2026-12-01, 26 KB frames at 20 fps)
STREAM_FPS_CAP = 20
STREAM_SEND_BUFFER = 32 * 1024 # SO_SNDBUF per stream viewer (Linux doubles it); 0 leaves it to the OS. For a viewer
                               # whose WiFi link stalled, the Pi queued 1.3 MB of old video by default and 64 KB,
                               # about three frames, with this (2026-12-02)
CAMERA_HFOV_DEG = 60           # approx. horizontal field of view; sets degrees per pixel for click-to-aim,
                               # the tracker and the dev-mode virtual view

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
TRACKING_SMOOTHING = 0.19      # s; time constant with which the aim follows the target's estimated position.
                               # Lower is snappier and overshoots more when TRACKING_LATENCY or CAMERA_HFOV_DEG is off
TRACKING_LATENCY = 0.15        # s between the turret being at a pose and a frame showing it arriving: camera
                               # exposure and transfer plus the servos' lag behind their pulses. A guess, not
                               # measured on the turret. In simulation a value up to 0.1 s too high only slows
                               # the approach, while one 0.05 s too low overshoots just under 2 degrees
TRACKING_DEAD_ZONE = 20        # pixels from center to ignore
TRACKING_DEAD_ZONE_BOX = 0.15   # ...but never wider than this fraction of the target box, so far (small)
                               # targets settle inside the sentry's box test (keep < SENTRY_BOX_MARGIN)
TRACKING_AIM_HEIGHT = 0.45     # aim point down the person's box (0 = top). Center mass, not the head: it fires darts at people
TRACKING_FPS = 10              # 15 and 20 changed nothing measurable in simulation (camera latency, detection
                               # time and smoothing set the delay, not the frame interval), and the Pi has no fan:
                               # a two-minute benchmark with detection at 10 to 20 Hz took it from 62 to 84 C (2026-12-01)
TRACKING_DOWNSCALE_WIDTH = 480
TRACKING_DOWNSCALE_HEIGHT = 360

# --- Scan (patrol when no target) ---
SCAN_SPEED = 5                 # deg/s of pan while scanning
SCAN_Y_ANGLE = 110             # fixed Y angle during scan
SCAN_Y_SPEED = 10              # deg/s at which Y eases back to SCAN_Y_ANGLE

# --- Safety ---
# The server boots disarmed; fire commands are ignored until someone arms it.
ARM_TIMEOUT = 300              # s without human input before auto-disarm (0 = never). Sentry shots don't count
MAGAZINE_SIZE = 20             # darts per reload; the UI counts down from this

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
# Extra host names the turret answers to. IP addresses, single-label names
# (localhost, raspberrypi) and .local names always work; any other name in the
# address bar gets a 403 unless it's listed here, e.g. ["turret.lan"]. See host_guard.py.
ALLOWED_HOSTS: list[str] = []
TELEMETRY_HZ = 15              # turret position broadcasts to the UI (only sent when it changes)
# SWARM_LOG=DEBUG adds the tracker's per-frame lines and the motion loop's timing reports
LOG_LEVEL = os.environ.get("SWARM_LOG", "INFO").upper()
