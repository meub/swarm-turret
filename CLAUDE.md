# SwarmTurret — Project Guide

## Architecture

Single Flask-SocketIO server (`app.py`) on port 5000. No multiprocessing — uses `threading.Lock` for servo access and daemon threads for trigger/tracking. Deployed on Pi 5 via systemd (`swarm-turret.service`).

### File Structure
```
app.py                  # Flask-SocketIO server (routes, websocket handlers)
config.py               # All constants (pins, angles, timing, camera, tracking, dev mode)
host_guard.py           # WSGI wrapper: 403 for Host names that aren't this machine (DNS rebinding)
swarm-turret.service    # systemd unit file for auto-start on boot
turret/
  servo.py              # Servo class — input mapping, target angle + trapezoidal motion step
  trigger.py            # Trigger class — non-blocking threaded fire sequence
  controller.py         # TurretController facade — servos + trigger, 50 Hz motion loop, pose history, click-to-aim, telemetry
  fire_control.py       # FireControl — arm switch + auto-safe timeout, magazine, shot count, sentry switch
  boresight.py          # Boresight — where darts land in the view; saved to calibration.json (gitignored)
camera/
  capture.py            # Threaded camera capture + MJPEG generator (each frame encoded once, sent once per viewer)
  virtual.py            # Dev-mode virtual pan/tilt: crops a window the servo angles slide around
tracking/
  detector.py           # MobileNet-SSD (OpenCV DNN) person detector, HOG fallback; make_detector()
  steering.py           # Steering: per-frame target choice, smoothed aim at the target's estimated angle, scan patrol. Pure logic, no OpenCV
  tracker.py            # Tracker thread: camera frame -> detector -> Steering -> servos, reports each frame
  sentry.py             # Sentry state machine — when to auto-fire from tracker frames
scripts/
  get_model.sh          # Downloads the SSD model into models/ (gitignored), hash-pinned
tests/                  # pytest: fire control, sentry, boresight, steering, trigger, servo, host guard, tracker thread, pose history, camera stream (no hardware)
static/
  js/app.js             # Vanilla JS: one aim target steered by keys, aim pad, joystick, gamepad; HUD, overlay, kill cam
  css/styles.css        # Dark HUD theme; tokens on :root
templates/
  index.html            # Single page — video stage + HUD, mode switch, aim pad / joystick, fire, kill cam
keyboard-control.py     # Standalone servo test/calibration script (pre-refactor, unchanged)
start.sh                # Runs `python app.py`
stop.sh                 # SIGTERMs the turret server (so servos go limp), nothing else
```

## Key Design Decisions

- **Threading over multiprocessing**: Servos use `threading.Lock` instead of `multiprocessing.Process` + `Queue`. Simpler, no IPC overhead.
- **Single server**: Video feed is same-origin (`/video_feed`), no hard-coded IPs, no CORS needed.
- **Same-origin sockets only**: `SocketIO()` has no `cors_allowed_origins`, so only the turret's own page can connect. It was `"*"`, which let any website open in a LAN browser fire the turret. That check compares Origin with the request's own Host header, so on its own a DNS-rebinding page passes it (its domain resolves to the Pi, and Origin and Host both carry that domain). `HostGuard` (`host_guard.py`) wraps the whole WSGI app, Socket.IO endpoint and camera stream included, and answers 403 unless Host is an IP address, a single-label name, a `.local` name, or listed in `ALLOWED_HOSTS`. Dev mode binds `127.0.0.1` (it serves the laptop webcam); override with `SWARM_HOST`.
- **Arm interlock (`FireControl`)**: boots SAFE; every fire path (button, Space, gamepad, sentry) goes through `fire_control.check()`. Arming is a deliberate UI action (lift the flip-up cover). It lapses after `ARM_TIMEOUT` without human input (sentry shots don't count), when the client that armed it disconnects, when the last client disconnects (which also stops tracking), and on restart. Sentry also lapses when the client that switched it on disconnects. `FireControl` records both sids (`arm(by=)`, `set_sentry(by=)`, `client_left()`); "last client left" alone let a phone that dropped off WiFi leave sentry running for the whole timeout while a tab sat open on another machine. A reconnect gets a new sid, so a client that drops and comes back finds it SAFE (possibly a few seconds after reconnecting, when the server times out the old link). Disarming turns sentry off. `check()` applies the timeout itself, so the interlock doesn't depend on the telemetry thread staying alive. The client also refuses locally while safe, but the server is the authority.
- **No replayed commands**: Socket.IO clients queue plain `emit`s while offline and send them on reconnect, so a tap on the cover during a dropout armed the turret minutes later. State-changing emits go through `command()` in app.js, which drops them while disconnected; fire and position are `volatile`.
- **Fast dead-link detection**: `ping_interval=5, ping_timeout=5` (engineio defaults 25 + 20 s). A phone that leaves WiFi sends no close frame; this bounds how long an armed sentry outlives its operator's link to ~10 s.
- **Magazine**: server-owned count, shared by all clients. Manual fire on 0 is allowed (the count can be wrong; a person can see the barrel); sentry won't fire on 0.
- **Boresight**: the barrel is off the camera axis, so `Boresight` stores where darts actually land as a 0..1 view point. The reticle, click-to-aim, the tracker's error and the sentry's on-target test all use it instead of the frame center.
- **Sentry**: `tracking/sentry.py` is a named-state machine (idle / acquiring / cooldown). It fires when the boresight sits inside the target box minus `SENTRY_BOX_MARGIN` for `SENTRY_HOLD`, then waits `SENTRY_COOLDOWN`. Runs in `app.publish_detections` (tracker thread); requires armed + tracking + sentry switch. The hold must be seen over live frames: the tracker skips frames it already processed (camera `get_frame_seq()`), and a gap over `SENTRY_MAX_GAP` between frames restarts the hold, so a frozen camera can't complete it. Tracking start resets the sentry switch.
- **Fault handling**: `Servo._write` records the angle only after the I2C write lands (recording first made a failed last write of a move look settled, so it was never retried, and telemetry reported a position the servo never got); an exception in the tracker loop stops that run, goes SAFE and broadcasts status (`Tracker(on_fault=...)`; it used to leave a dead thread with `is_active()` true, so the UI said Auto-track and manual aim stayed locked out); an I2C error in the motion loop is logged and retried (it used to kill the thread silently); the trigger resets in `finally` and retries with backoff until the write lands, holding the cycle lock so every fire is refused meanwhile (a failed reset used to leave it pulled); the camera sleeps and reopens on failed reads and `get_frame()` returns `None` after 1 s without a good frame (it used to serve the last frame forever), and `status.camera` tells clients, because a browser keeps showing the last MJPEG frame when the stream stalls (the page shows "No signal" for a dead camera, a failed stream or a lost link); a ServoKit init failure on the Pi raises instead of running as a stub.
- **`async_mode='threading'`**: Avoids gevent monkey-patching conflicts with OpenCV threads.
- **Dev mode** (`SWARM_DEV=1`): Stubs out ServoKit hardware, uses laptop webcam. The stream and tracker see a window (`VIRTUAL_VIEW_FRACTION` of the webcam frame) that the virtual servo angles slide around (`camera/virtual.py`), so tracking runs closed loop on a laptop. The view shows the pose from `TRACKING_LATENCY` ago, so the laptop loop has the camera lag the tracker allows for. Pixels per degree come from `CAMERA_HFOV_DEG`, so loop gain is close to the real turret's; visible travel is about ±30° before the window hits the frame edge. Direction model follows desktop WASD: lower X angle pans right, lower Y angle tilts up.
- **One tracker thread at a time**: `Tracker.start()` joins the previous loop before starting; two loops would share one `cv2.dnn` net, which isn't thread-safe.
- **Tracker reports through a callback**: `Tracker(on_update=...)` gets a payload after every processed frame; `app.py` broadcasts it as `detections`. The tracker has no socketio dependency.
- **Steering is separate from the tracker thread**: `tracking/steering.py` decides, per frame, who to follow and what angles to command, from plain numbers (detections, frame size, boresight, pose, time since the last frame). It works in seconds and degrees, so it behaves the same at any frame rate or resolution. `tests/test_steering.py` covers the direction signs, dead zone, target choice and scan, plus a closed-loop run against the virtual-camera model, so gain and sign changes can be checked off the Pi.
- **Tracking blocks manual control**: When tracker is active, websocket position commands are ignored (fire still works).
- **`allow_unsafe_werkzeug=True`**: Required because Flask-SocketIO runs Werkzeug dev server, which refuses to start without `debug=True` unless this flag is set.
- **`PYTHONUNBUFFERED=1`** in systemd service: Required for print() output to appear in `journalctl` logs immediately.
- **Home on boot, go limp on shutdown**: Servos are commanded to their midpoint at init and the trigger to its reset angle. SIGTERM/SIGINT stops tracking, waits out any in-flight shot, then sets every servo `angle = None`. The PCA9685 keeps pulsing after the process exits, so without this the servos hold (and buzz) forever and a crash mid-fire leaves the trigger pulled.
- **Servo motion is smoothed server-side**: `Servo.set_angle` only sets a target; `TurretController`'s 50 Hz loop calls `step()`, which moves toward it under `SERVO_MAX_SPEED` / `SERVO_ACCEL` (trapezoidal, using the discrete-time braking speed so moves end without a jolt), then through a `SERVO_SMOOTHING` moving average. The average turns the trapezoid's instant acceleration switches into ramps (an S-curve, about 5x lower jerk at 0.12 s), meant to stop the belt-driven Y axis ringing on starts and stops; it can't overshoot and adds window/2 of lag. Commanding angles directly made the servos start and stop at full speed, which shook the barrel and camera. `get_angle()` is where the servo is now; `get_target()` is where it's going. Homing at boot jumps (position unknown).
- **Socket.IO client is vendored** (`static/js/socket.io-4.7.5.min.js`): the turret must work on a LAN with no internet.
- **Client aim model**: the page keeps one aim target (-1..1, +x right, +y up). Keys, gamepad stick and the touch joystick are *rate* inputs (offset = speed, squared response, release = hold); the aim pad sets it directly. Clients stop steering after 400 ms idle and adopt the server's `target` from telemetry, so moves by the tracker, click-to-aim or another client show up everywhere.
- **Trigger cycle lock**: One fire cycle (pull, hold, reset, `TRIGGER_DEBOUNCE` recovery) holds a lock; presses during a cycle are dropped.
- **Motion loop runs against the clock**: ticks are scheduled by deadline (`next_tick += dt`). Sleeping a full `dt` after each tick's work ran below 50 Hz while `step()` still assumed 20 ms, so moves came out slower than configured (49.1 Hz with the detector on, in a Pi benchmark of both loop styles, 2026-12-01). The loop reports its worst lateness every 10 s through `logging` (`swarm.turret`): INFO when a tick was more than 5 ms late, DEBUG otherwise. In that benchmark, with SSD detection at 10 Hz and a stream viewer, the worst tick was 2 to 3 ms late on OpenCV's default 4 threads, so the thread count is left alone (`cv2.setNumThreads(3)` slowed detection from 52 to 57 ms and was no better; 2 threads cut lateness to 0.3 ms but detection took 68 ms).
- **Pose history**: the motion loop records the servo angles every tick, and `TurretController.angles_at(t)` returns them for the last second. Camera frames carry their arrival time (`get_frame_seq()` returns `(frame, seq, frame_at)`), so the tracker can ask where the turret pointed when a frame was taken.
- **Video stream**: each camera frame is JPEG-encoded once (`Camera.get_jpeg()`) however many viewers are connected, and each viewer is sent each frame once, at most `STREAM_FPS_CAP` per second (a `threading.Condition` wakes the generators on a new frame). It used to encode per viewer and resend the latest frame on a timer: on the Pi 49 of 199 frames were repeats, with the camera at about 15 fps in low light. `video_feed` caps the viewer socket's `SO_SNDBUF` (`STREAM_SEND_BUFFER`), because frames already handed to the kernel are delivered however old they are. For a viewer over WiFi that stopped reading, the Pi queued 1.3 MB by default and 64 KB with the cap (2026-12-02). At quality 70 the stream measured 4.2 Mbit/s (26 KB frames at 20 fps).
- **Logging**: per-frame tracker lines and the motion loop's timing report go through `logging` under `swarm.*` at DEBUG; set `SWARM_LOG=DEBUG` to see them. At two lines a frame they were about 70,000 journal lines per hour of tracking. Everything else still uses `print`.
- **The Pi has no fan**: it idles at about 62 °C. A two-minute benchmark with detection at 10 to 20 Hz took it to 84 °C and tripped the soft temperature limit, and the kernel logged under-voltage twice during it (2026-12-01; it had also logged one on 2026-11-27). That, plus no measurable gain in simulation, is why `TRACKING_FPS` stays at 10.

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
- `arm` event: `{armed: true/false}`
- `reload` event: refill the magazine
- `sentry` event: `{enabled}`. Only takes effect while armed and tracking.
- `boresight` event: `{point: [fx, fy]}` where a dart hit, or `{reset: true}`
- `aim_at` event: `{point: [fx, fy]}` (0..1 of the video): turn so that point lands on the boresight. Offsets from the servos' live angles (the clicked image shows the live pose), so a double-click doesn't turn twice as far. Uses `CAMERA_HFOV_DEG`, so calibrate it if clicks land short or long. Ignored while tracking.
- `ping_check` (with ack): the server returns `true`; the client times the round trip.

Server → Client:
- `status` event: `{tracking, camera, armed, sentry, rounds, magazine, shots, disarm_in, boresight}`. `camera` is false when no frame has arrived for 1 s. Sent on connect, broadcast on every change, and every 5 s while armed (keeps each client's auto-safe countdown right).
- `turret` event: `{target: [x, y], actual: [x, y], pan, tilt}`. `target`/`actual` are -1..1 input (actual trails target while the motion loop eases); `pan`/`tilt` are live degrees from center, right/up positive. Sent on connect and broadcast at up to `TELEMETRY_HZ` when it changes.
- `fired` event: `{shots, rounds, sentry, cycle_ms}`. Broadcast when the trigger accepts a shot (not for presses dropped mid-cycle); clients flash, run the cooldown ring for `cycle_ms` and grab a kill-cam frame.
- `fire_blocked` event: `{reason}` (`safe` / `empty` / `cycling`), to the client that pressed fire only.

- `detections` event (broadcast after every tracking frame): `{state, boxes, target, aim, detect_ms, sentry}` (`sentry` is the sentry state, or null when it's off). `state` is `locked` / `searching` / `scanning`. `boxes` and `target` are `[x, y, w, h]` and `aim` is `[x, y]`, all as 0..1 fractions of the frame the tracker processed, so clients draw them at any display size. The client draws them on `#overlay-canvas` over the video and ignores them while its toggle is off.

Clients send position only when it changes, and all `control` emits are `volatile` (dropped while disconnected rather than replayed on reconnect).

## Tracking System

### Detection
- **MobileNet-SSD** (Caffe, PASCAL VOC person class) via `cv2.dnn`, 300x300 input, `SSD_CONFIDENCE = 0.5`. No pip dependency, just the model files from `scripts/get_model.sh`. Measured 2026-11-30 at 640x480: 49 ms/frame on the Pi 5 vs 104 ms for HOG, and it found people HOG missed.
- **HOG+SVM** fallback (`DETECTOR = "hog"`, or automatic if the model files are missing): downscaled 480x360, `MIN_WEIGHT = 0.3`, `winStride=(4,4)`, `padding=(8,8)`, `scale=1.05`.

### Control Loop
- **Steers to an estimate of where the target is**: `pose_at_capture + error_px * CAMERA_HFOV_DEG / frame_width` is the target's position in servo angles. The command eases toward it with time constant `TRACKING_SMOOTHING` (0.19 s): `cmd += (1 - exp(-dt / TRACKING_SMOOTHING)) * (estimate - cmd)`. `pose_at_capture` is `turret.angles_at(frame_at - TRACKING_LATENCY)`. This replaced `new_angle = current + error * P_GAIN` (0.03 deg/px), which added each frame's error to wherever the servos had got to since the frame, so part of it was applied twice, and which changed strength with the frame width.
- **`TRACKING_LATENCY`** (0.15 s) is camera exposure and transfer plus the servos' lag. It is a guess, not measured on the turret. In simulation (the real `Servo` and `Steering`, 49 ms detection, a person 20° off axis): no overshoot for a true latency of 0.05 to 0.15 s, and 1.7° at 0.2 s, where the old loop overshot 2.1° at 0.15 s and 4.1° at 0.2 s. Time to settle within 2° at a true latency of 0.15 s is 0.62 s against the old loop's 1.08 s; at 0.1 s it is 0.84 s against 0.62 s (slower, without the old loop's 0.7° overshoot).
- **Dead zone**: 20px, but never wider than `TRACKING_DEAD_ZONE_BOX` (15%) of the target box. A fixed 20 px let the turret settle off a distant person entirely, so the sentry's box test never passed.
- **Aim point**: `TRACKING_AIM_HEIGHT` (0.45) down the box: center mass, not the head, since it fires darts at people
- **Target choice**: the person nearest last frame's aim point (for up to `STICKY_FOR`, 0.6 s, without a detection), else the largest. The detector reorders boxes every frame.
- **Steers toward the boresight**, not the frame center
- **Frame center** comes from the processed frame's shape, not `CAMERA_WIDTH/HEIGHT` (the camera may not honor the requested size; dev mode's view is smaller)
- **Error signs**: X negated, Y not (see Direction model above)

### Scan/Patrol Mode
- Activates after `SCAN_AFTER` (3 s) without a detection
- Sweeps X-axis back and forth at `SCAN_SPEED` (5°/s) between servo limits
- Y-axis returns to `SCAN_Y_ANGLE` (110°) at `SCAN_Y_SPEED` (10°/s)
- The sweep advances from its own position, not the measured pose, and one step covers at most 0.25 s: servo lag doesn't change its speed, and a camera stall isn't followed by a lunge

### Current Status & Known Issues
- The control loop is tuned in simulation only, not on hardware. If the turret overshoots a person who stops, raise `TRACKING_LATENCY` (or `TRACKING_SMOOTHING`); if it is slow to arrive, lower `TRACKING_SMOOTHING`. `SWARM_LOG=DEBUG` logs each frame's error and angles.
- No velocity lead: a person walking across at 20°/s is trailed by about 9° (the old loop did the same).
- `CAMERA_HFOV_DEG` now sets the tracker's strength as well as click-to-aim: with a lens narrower than configured it overshoots (2° at a real 48° against the configured 60°, in simulation).

## Deployment

Pi is at `192.168.1.172` on the LAN. Deploy workflow:
```bash
# Push from laptop
git push

# On Pi
cd ~/swarm-turret && git pull
./scripts/get_model.sh                               # first time, or when the model changes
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

# Per-frame tracker lines and motion loop timing (on the Pi: stop the service, then SWARM_LOG=DEBUG sh start.sh)
SWARM_LOG=DEBUG SWARM_DEV=1 SWARM_PORT=5055 python app.py

# Tests (no hardware; pytest is a dev-only dependency). test_tracker.py needs OpenCV and skips without it
python -m pytest tests

# Laptop .venv: requirements.txt is a Pi freeze (RPi.GPIO, lgpio...) and won't install on macOS
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python Flask==3.1.0 Flask-SocketIO==5.5.1 python-engineio==4.12.0 \
    python-socketio==5.13.0 simple-websocket==1.1.0 Werkzeug==3.1.3 numpy==2.2.5 opencv-python==4.11.0.86 pytest
```

## Dependencies

Core: Flask, Flask-SocketIO, opencv-python, adafruit-circuitpython-servokit, numpy.
No jQuery, no gevent, no flask-cors.
