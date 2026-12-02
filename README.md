
# The SwarmTurret

This is the web app for a 3D printed, websockets controlled Nerf turret with streaming video. It's powered by a Raspberry Pi 5 and three servos for the X axis, Y axis and firing control. See the turret in action [here](https://www.youtube.com/watch?v=2ocf1J5Sax4). It has a dedicated mobile and desktop web interface with streaming video that allows it to be controlled via WebSockets from a computer or mobile device. I've tested on Google Chrome on iOS, Mac and Windows but it is working for me on those platforms. This project was heavily inspired by [Tobias Weis' robotcontrol-javascript project](https://github.com/TobiasWeis/robotcontrol-javascript).

* [Build Guide](https://www.instructables.com/The-SwarmTurret-Wifi-Controlled-Foam-Dart-Turret/)
* [3D Parts](https://www.printables.com/model/1295975-swarmturret-v2-wifi-controlled-foam-dart-turret)

## Architecture

A single Flask-SocketIO server (`app.py`) handles both video streaming and WebSocket control on port 5000. Hardware control uses threading instead of multiprocessing. An autonomous tracking mode detects people with MobileNet-SSD through OpenCV and steers the turret to follow them.

```
app.py              # Single server (video + control)
config.py           # All constants and settings
swarm-turret.service # systemd unit for auto-start
turret/             # Servo and trigger control
camera/             # Threaded video capture + MJPEG streaming
tracking/           # Autonomous person detection and tracking
static/             # JS (vanilla, no jQuery), CSS, images
templates/          # HTML
```

## Setup

    # Create Virtual Environment
    python3 -m venv .venv
    source .venv/bin/activate

    # Need to do this for some reason (https://stackoverflow.com/a/78935504/515367)
    pip install setuptools==57.5.0

    # Install packages
    pip install -r requirements.txt

    # Person detector model (23 MB, not in git; the tracker falls back to HOG without it)
    ./scripts/get_model.sh

    # Run app
    sh start.sh

## Dev Mode

You can develop and test the UI, video streaming, and tracking logic on your laptop without a Pi:

    SWARM_DEV=1 python app.py

This stubs out servo hardware (logs to console instead) and uses your laptop webcam. Open `http://localhost:5000` in your browser. On macOS, AirPlay Receiver holds port 5000, so pick another one:

    SWARM_DEV=1 SWARM_PORT=5055 python app.py

Since a laptop webcam can't move, dev mode simulates pan and tilt: the video shows a window cropped from the webcam frame, and aiming (WASD, joystick, or tracking) slides that window around. Tracking can follow you in front of the laptop the same way it would on the turret.

## Deployment (Pi)

The included systemd service file auto-starts the turret on boot:

    sudo cp swarm-turret.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable swarm-turret
    sudo systemctl start swarm-turret

Check logs with `journalctl -u swarm-turret -f`. Set `SWARM_LOG=DEBUG` in the environment for per-frame tracker lines and motion loop timing.

To deploy updates:

    cd ~/swarm-turret && git pull && sudo systemctl restart swarm-turret

## Getting Started

This project assumes you have the hardware required and have plugged your servos into the servo HAT: X axis (pin 12), Y axis (pin 14), and trigger (pin 13). All pin assignments and angle ranges are configured in `config.py`.

The `keyboard-control.py` script makes it easy to test servo movement from a USB keyboard for calibration.

## Controls

The page shows the camera with a HUD (pan/tilt readout, tracking state, detection boxes while tracking) and works on desktop and phones.

**Desktop:**
- **WASD / arrows**: aim (hold **Shift** for fine aim)
- **Click the video**: turn to center that spot
- **Aim pad**: click or drag to point the turret directly
- **Space**: fire (when armed). **R**: reload. **C**: center. **T**: toggle tracking

**Mobile:**
- **Joystick**: aim. Thumb offset sets speed; let go and it holds position
- **Tap the video**: turn to center that spot
- **Fire button**: works while steering with the other thumb

**Gamepad** (any browser-supported controller): left stick aims, A or right trigger fires, LB fine aim, B centers, Y toggles tracking.

The fire button clicks when pressed (mute it with the speaker icon), buzzes on phones that support vibration, and gives a dull thud if pressed while the trigger is still recovering from the last shot. **Safety:** the turret starts every boot in **Safe**. Lift the striped cover over the fire button to arm it; Fire, Space, gamepad and sentry are all refused until then. It goes back to Safe after 5 minutes without input, when the device that armed it disconnects, when the last viewer closes the page, or with the **Safe** button. Sentry also switches off when the device that turned it on disconnects.

**Magazine:** the counter under the fire button counts down per shot (set `MAGAZINE_SIZE` in `config.py` to your magazine). **Reload** or **R** refills it.

**Boresight:** the barrel sits beside the camera, so darts don't land at the frame center. Fire at a wall, press **Calibrate**, then click where the dart hit. The reticle moves there, and click-to-aim, tracking and sentry all aim with it. It's saved on the Pi.

Every shot flashes the HUD, counts toward the shared shot counter, and adds a gun-camera frame to the **kill cam** strip (click one to download it).

**Autonomous Tracking:**
- Switch the mode to **Auto-track** (or press **T**)
- Follows the largest person in view, and stays on them when others walk in
- When no target is found, the turret scans back and forth looking for targets
- While tracking, detections are bracketed on the video: the chosen target in red, with a dashed line from the reticle to the aim point, plus the tracker state (locked, searching, scanning) and detection time
- Manual aiming is disabled while tracking is active (fire still works)
- **Sentry**: while armed and tracking, flip the Sentry switch and the turret fires on its own once the boresight has been on the target for 0.4 s, then waits 1.5 s. It never fires on an empty magazine
- Detection uses MobileNet-SSD through OpenCV (about 50 ms per frame on the Pi 5), aiming at center mass

## Configuration

All settings are in `config.py`:
- Servo pins, angle ranges, and inversion flags
- Servo motion smoothing (max speed, acceleration)
- Trigger timing (fire duration, debounce)
- Camera settings (resolution, FPS, JPEG quality, stream FPS cap and send buffer, field of view for click-to-aim and tracking)
- Detector (SSD or HOG) and confidence
- Tracking parameters (smoothing, camera latency, dead zone, aim height, detection FPS)
- Safety (arm timeout, magazine size), sentry timing, boresight limits
- Scan/patrol settings (speed, Y angle)
- Server host/port, and extra host names it answers to (`ALLOWED_HOSTS`). Open the page by IP address or `.local` name; any other DNS name gets a 403 until it's listed
- Dev mode flag

## Status

**Working:**
- Manual control (keyboard, click-to-aim, aim pad, touch joystick, gamepad)
- Video streaming (MJPEG, configurable quality/FPS)
- Firing mechanism, shot counter, kill cam
- Autonomous tracking (detects and follows people)
- Scan/patrol mode (sweeps when no target)
- Dev mode for off-Pi development
- Auto-start via systemd

**Known Issues:**
- The tracking loop was retuned in simulation only. `TRACKING_LATENCY` (camera plus servo lag, 0.15 s) is a guess: raise it if the turret overshoots a person who stops, and lower `TRACKING_SMOOTHING` if it is slow to arrive
- Sentry and boresight are new and untested on hardware
