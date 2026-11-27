import os
import signal

from flask import Flask, render_template, Response
from flask_socketio import SocketIO, emit

from config import (
    DEV_MODE, SERVER_HOST, SERVER_PORT, TELEMETRY_HZ,
    TRIGGER_FIRE_DURATION, TRIGGER_DEBOUNCE,
)
from turret.controller import TurretController
from camera.capture import Camera
from camera.virtual import VirtualPanTiltCamera
from tracking.tracker import Tracker

app = Flask(__name__)
app.config['SECRET_KEY'] = 'secret'

socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# Init hardware
turret = TurretController()

# Init camera. In dev mode the webcam can't move, so view a window that the
# virtual servos slide around (closes the tracking loop on a laptop).
camera = VirtualPanTiltCamera(turret) if DEV_MODE else Camera()
camera.start()


def publish_detections(payload: dict) -> None:
    # Called from the tracker thread after every processed frame; drives the UI overlay
    socketio.emit('detections', payload, namespace='/control')


# Init tracker
tracker = Tracker(camera, turret, on_update=publish_detections)


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/video_feed')
def video_feed():
    return Response(camera.generate_mjpeg(),
                    mimetype='multipart/x-mixed-replace; boundary=frame')


@socketio.on('control', namespace='/control')
def handle_control(message):
    data = message['data']

    if 'position' in data:
        if not tracker.is_active():
            x = data['position'][0]
            y = data['position'][1]
            turret.set_position(x, y)
    elif 'A' in data:
        fire()


# Shots accepted since boot. Increments can't overlap: the trigger accepts at most
# one shot per fire cycle.
shots = 0


def fire() -> None:
    global shots
    if turret.fire():
        shots += 1
        # Every client flashes, counts, and grabs a kill-cam frame; cycle_ms
        # drives the fire button's cooldown ring
        socketio.emit('fired', {
            'shots': shots,
            'cycle_ms': round((TRIGGER_FIRE_DURATION + TRIGGER_DEBOUNCE) * 1000),
        }, namespace='/control')


@socketio.on('aim_at', namespace='/control')
def handle_aim_at(message: dict) -> None:
    """Click-to-aim: {point: [fx, fy]} as 0..1 fractions of the video."""
    if tracker.is_active():
        return
    frame = camera.get_frame()
    if frame is None:
        return
    h, w = frame.shape[:2]
    fx, fy = message['point']
    turret.aim_at(min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy)), h / w)


@socketio.on('ping_check', namespace='/control')
def handle_ping_check() -> bool:
    # The return value goes back as the ack; the client times the round trip
    return True


def telemetry_loop() -> None:
    """Broadcast where the turret is pointing, so every client's HUD and aim pad
    follow moves made by the tracker, click-to-aim, or another client."""
    last = None
    while True:
        socketio.sleep(1.0 / TELEMETRY_HZ)
        snap = turret.telemetry()
        if snap != last:
            socketio.emit('turret', snap, namespace='/control')
            last = snap


def status_payload() -> dict:
    return {'active': tracker.is_active(), 'shots': shots}


@socketio.on('connect', namespace='/control')
def handle_connect(auth=None):
    emit('tracking_status', status_payload())
    # The broadcast loop only sends changes, so a new client needs the current state
    emit('turret', turret.telemetry())


@socketio.on('tracking', namespace='/control')
def handle_tracking(message):
    print(f"[Server] Tracking event received: {message}")
    enabled = message.get('enabled', False)
    if enabled:
        tracker.start()
    else:
        tracker.stop()
    # Broadcast so every open client's toggle stays in sync
    socketio.emit('tracking_status', status_payload(), namespace='/control')


@socketio.on_error_default
def default_error_handler(e):
    print(f"[SocketIO] Error: {e}")


def shutdown(signum, frame):
    """systemctl stop sends SIGTERM; without a handler Python exits with no cleanup."""
    print(f"[Server] Signal {signum}, releasing turret")
    tracker.stop()
    turret.release()
    print("[Server] Turret released")
    # Not sys.exit: interpreter teardown kills the daemon camera thread while it is
    # blocked inside OpenCV's C++ cap.read(), and glibc aborts with "FATAL: exception
    # not rethrown" (seen on the Pi 2026-11-26, unit marked failed). Hardware is
    # already released, so skip teardown.
    os._exit(0)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    socketio.start_background_task(telemetry_loop)
    socketio.run(app, host=SERVER_HOST, port=SERVER_PORT,
                 debug=DEV_MODE, use_reloader=False,
                 allow_unsafe_werkzeug=True)
