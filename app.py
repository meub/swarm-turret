import os
import signal

from flask import Flask, render_template, Response
from flask_socketio import SocketIO, emit

from config import DEV_MODE, SERVER_HOST, SERVER_PORT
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
        turret.fire()


def status_payload() -> dict:
    # position lets clients resync their aim state, so the first manual move
    # after tracking (or after page load) starts from where the turret is
    return {'active': tracker.is_active(), 'position': list(turret.get_position())}


@socketio.on('connect', namespace='/control')
def handle_connect(auth=None):
    emit('tracking_status', status_payload())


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
    socketio.run(app, host=SERVER_HOST, port=SERVER_PORT,
                 debug=DEV_MODE, use_reloader=False,
                 allow_unsafe_werkzeug=True)
