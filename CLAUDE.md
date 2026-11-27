# SwarmTurret — Project Guide

## Architecture

Single Flask-SocketIO server (`app.py`) on port 5000. No multiprocessing — uses `threading.Lock` for servo access and daemon threads for trigger/tracking. Deployed on Pi 5 via systemd (`swarm-turret.service`).

### File Structure
```
app.py                  # Flask-SocketIO server (routes, websocket handlers)
config.py               # All constants (pins, angles, timing, camera, tracking, dev mode)
swarm-turret.service    # systemd unit file for auto-start on boot
turret/
  servo.py              # Servo class — input mapping, target angle + trapezoidal motion step
  trigger.py            # Trigger class — non-blocking threaded fire sequence
  controller.py         # TurretController facade — servos + trigger, 50 Hz motion loop, click-to-aim, telemetry
camera/
  capture.py            # Threaded camera capture + MJPEG generator
  virtual.py            # Dev-mode virtual pan/tilt: crops a window the servo angles slide around
tracking/
  detector.py           # HOG+SVM person detector (downscaled, weight-filtered)
  tracker.py            # Proportional control loop + scan patrol mode
static/
  js/app.js             # Vanilla JS: one aim target steered by keys, aim pad, joystick, gamepad; HUD, overlay, kill cam
  css/styles.css        # Dark HUD theme; tokens on :root
templates/
  index.html            # Single page — video stage + HUD, mode switch, aim pad / joystick, fire, kill cam
keyboard-control.py     # Standalone servo test/calibration script (pre-refactor, unchanged)
start.sh                # Runs `python app.py`
stop.sh                 # Kills all python processes
```

## Key Design Decisions

- **Threading over multiprocessing**: Servos use `threading.Lock` instead of `multiprocessing.Process` + `Queue`. Simpler, no IPC overhead.
- **Single server**: Video feed is same-origin (`/video_feed`), no hard-coded IPs, no CORS needed.
- **`async_mode='threading'`**: Avoids gevent monkey-patching conflicts with OpenCV threads.
- **Dev mode** (`SWARM_DEV=1`): Stubs out ServoKit hardware, uses laptop webcam. The stream and tracker see a window (`VIRTUAL_VIEW_FRACTION` of the webcam frame) that the virtual servo angles slide around (`camera/virtual.py`), so tracking runs closed loop on a laptop. Pixels per degree come from `CAMERA_HFOV_DEG`, so loop gain is close to the real turret's; visible travel is about ±30° before the window hits the frame edge. Direction model follows desktop WASD: lower X angle pans right, lower Y angle tilts up.
- **Tracker reports through a callback**: `Tracker(on_update=...)` gets a payload after every processed frame; `app.py` broadcasts it as `detections`. The tracker has no socketio dependency.
- **Tracking blocks manual control**: When tracker is active, websocket position commands are ignored (fire still works).
- **`allow_unsafe_werkzeug=True`**: Required because Flask-SocketIO runs Werkzeug dev server, which refuses to start without `debug=True` unless this flag is set.
- **`PYTHONUNBUFFERED=1`** in systemd service: Required for print() output to appear in `journalctl` logs immediately.
- **Home on boot, go limp on shutdown**: Servos are commanded to their midpoint at init and the trigger to its reset angle. SIGTERM/SIGINT stops tracking, waits out any in-flight shot, then sets every servo `angle = None`. The PCA9685 keeps pulsing after the process exits, so without this the servos hold (and buzz) forever and a crash mid-fire leaves the trigger pulled.
- **Servo motion is smoothed server-side**: `Servo.set_angle` only sets a target; `TurretController`'s 50 Hz loop calls `step()`, which moves toward it under `SERVO_MAX_SPEED` / `SERVO_ACCEL` (trapezoidal, using the discrete-time braking speed so moves end without a jolt), then through a `SERVO_SMOOTHING` moving average. The average turns the trapezoid's instant acceleration switches into ramps (an S-curve, about 5x lower jerk at 0.12 s), meant to stop the belt-driven Y axis ringing on starts and stops; it can't overshoot and adds window/2 of lag. Commanding angles directly made the servos start and stop at full speed, which shook the barrel and camera. `get_angle()` is where the servo is now; `get_target()` is where it's going. Homing at boot jumps (position unknown).
- **Client aim model**: the page keeps one aim target (-1..1, +x right, +y up). Keys, gamepad stick and the touch joystick are *rate* inputs (offset = speed, squared response, release = hold); the aim pad sets it directly. Clients stop steering after 400 ms idle and adopt the server's `target` from telemetry, so moves by the tracker, click-to-aim or another client show up everywhere.
- **Trigger cycle lock**: One fire cycle (pull, hold, reset, `TRIGGER_DEBOUNCE` recovery) holds a lock; presses during a cycle are dropped.

## Hardware

- **Pi 5** with PCA9685 servo HAT (16-channel, Adafruit ServoKit)
- **Pin 12** (X-axis servo): range 40–180°, inverted
- **Pin 14** (Y-axis servo): range 0–180°, inverted
- **Pin 13** (trigger servo): fires at 100°, resets to 0°

## Servo Mapping

Input from websocket is -1..1. Mapping: `inverted → normalize to 0..1 → scale to angle range`.
- Pin 12: input -1 → 180°, input 0 → 110°, input 1 → 40°
- Pin 14: input -1 → 180°, input 0 → 90°, input 1 → 0°

**Direction model** (matches WASD; verified for X on hardware, Y by the 2026-11-26 tracking log): lower X angle pans right, lower Y angle tilts up. So the tracker uses `err_x = -(det_x - cx)` but `err_y = +(det_y - cy)`. Y used to be negated too and drove the turret away from targets. The dev-mode virtual camera and click-to-aim use the same model.

## WebSocket Protocol

Namespace: `/control`

Client → Server:
- `control` event: `{data: {position: [x, y]}}` (normalized -1..1)
- `control` event: `{data: {A: 1}}` (fire)
- `tracking` event: `{enabled: true/false}`
- `aim_at` event: `{point: [fx, fy]}` (0..1 of the video): turn so that point is centered. Uses `CAMERA_HFOV_DEG`, so calibrate it if clicks land short or long. Ignored while tracking.
- `ping_check` (with ack): the server returns `true`; the client times the round trip.

Server → Client:
- `tracking_status` event: `{active, shots}`. Sent on connect and broadcast on every toggle.
- `turret` event: `{target: [x, y], actual: [x, y], pan, tilt}`. `target`/`actual` are -1..1 input (actual trails target while the motion loop eases); `pan`/`tilt` are live degrees from center, right/up positive. Sent on connect and broadcast at up to `TELEMETRY_HZ` when it changes.
- `fired` event: `{shots, cycle_ms}`. Broadcast when the trigger accepts a shot (not for presses dropped mid-cycle); clients flash, run the cooldown ring for `cycle_ms` and grab a kill-cam frame.

- `detections` event (broadcast after every tracking frame): `{state, boxes, target, aim, detect_ms}`. `state` is `locked` / `searching` / `scanning`. `boxes` and `target` are `[x, y, w, h]` and `aim` is `[x, y]`, all as 0..1 fractions of the frame the tracker processed, so clients draw them at any display size. The client draws them on `#overlay-canvas` over the video and ignores them while its toggle is off.

Clients send position only when it changes, and all `control` emits are `volatile` (dropped while disconnected rather than replayed on reconnect).

## Tracking System

### Detection
- **HOG+SVM** person detector via OpenCV (`cv2.HOGDescriptor`)
- Runs on downscaled 480x360 frames (~150-250ms per detection on Pi 5)
- Detections filtered by `MIN_WEIGHT = 0.3` to reduce false positives
- Parameters: `winStride=(4,4)`, `padding=(8,8)`, `scale=1.05`

### Control Loop
- **Proportional control**: `new_angle = current + error * P_GAIN` (P_GAIN = 0.03)
- **Dead zone**: 20px — ignores small errors to prevent jitter
- **Aim point**: Upper third of bounding box (head level, `by + bh * 0.3`)
- **Frame center** comes from the processed frame's shape, not `CAMERA_WIDTH/HEIGHT` (the camera may not honor the requested size; dev mode's view is smaller)
- **Error signs**: X negated, Y not (see Direction model above)

### Scan/Patrol Mode
- Activates after 30 consecutive frames with no detection
- Sweeps X-axis back and forth at 0.5°/frame between servo limits
- Y-axis gradually returns to `SCAN_Y_ANGLE` (110°) at 1°/frame

### Current Status & Known Issues
- HOG detection is sporadic — works but misses many frames (~1 in 5-10 frames detects)
- Y-axis may still oscillate due to HOG bounding box instability between frames
- False positives reduced but not eliminated (furniture/objects sometimes detected)
- Consider: switching to a faster/more reliable detector (e.g., MobileNet SSD or MediaPipe) would significantly improve tracking quality

## Deployment

Pi is at `192.168.1.172` on the LAN. Deploy workflow:
```bash
# Push from laptop
git push

# On Pi
cd ~/swarm-turret && git pull
sudo cp swarm-turret.service /etc/systemd/system/  # only if service file changed
sudo systemctl daemon-reload                         # only if service file changed
sudo systemctl restart swarm-turret

# Check logs
journalctl -u swarm-turret -f
```

## Running

```bash
# On Pi (via systemd, auto-starts on boot)
sudo systemctl start swarm-turret

# On Pi (manual)
sh start.sh

# Dev mode (laptop, no hardware). macOS AirPlay Receiver holds :5000, so override the port
SWARM_DEV=1 SWARM_PORT=5055 python app.py
```

## Dependencies

Core: Flask, Flask-SocketIO, opencv-python, adafruit-circuitpython-servokit, numpy.
No jQuery, no gevent, no flask-cors.
