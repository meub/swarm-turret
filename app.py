import logging
import os
import secrets
import signal
import socket
import threading
import time

from flask import Flask, render_template, Response, request
from flask_socketio import SocketIO, emit

from config import (
    DEV_MODE, SERVER_HOST, SERVER_PORT, TELEMETRY_HZ, LOG_LEVEL, STREAM_SEND_BUFFER,
    TRIGGER_FIRE_DURATION, TRIGGER_DEBOUNCE,
)
from turret.controller import TurretController
from turret.fire_control import FireControl, CYCLING, SAFE
from turret.boresight import Boresight
from host_guard import HostGuard
from camera.capture import Camera
from camera.virtual import VirtualPanTiltCamera
from tracking.tracker import Tracker
from tracking.sentry import Sentry

STATUS_REFRESH = 5.0  # s between status rebroadcasts while armed, so every client's disarm countdown stays right

# The root logger stays at INFO (Werkzeug's request lines); LOG_LEVEL only moves
# the turret's own loggers, so DEBUG doesn't bring every library's chatter along
logging.basicConfig(level=logging.INFO, format='%(message)s')
logging.getLogger('swarm').setLevel(LOG_LEVEL)

app = Flask(__name__)
# Nothing secret rides on the session today; a random per-boot key beats a
# hard-coded 'secret' if that ever changes
app.config['SECRET_KEY'] = os.environ.get('SWARM_SECRET_KEY') or secrets.token_hex(16)

# No cors_allowed_origins: Flask-SocketIO then accepts only the page's own
# origin. It was "*", which let any website open in any browser on the LAN
# connect to the turret and fire it.
# Fast pings: a phone that drops off WiFi sends no close frame, so the server
# only notices at ping timeout. The defaults (25 s + 20 s) left an armed sentry
# running ~45 s after its operator's link died; this makes it ~10 s.
socketio = SocketIO(app, async_mode='threading', ping_interval=5, ping_timeout=5)
# That same-origin check compares Origin with the request's own Host header, so
# a page that rebinds its domain to this address passes it. Refuse unknown host
# names outright. Outermost, so it covers the page, the camera stream and the
# Socket.IO endpoint (which never reaches Flask's routing).
app.wsgi_app = HostGuard(app.wsgi_app)

# Init hardware
turret = TurretController()
fire_control = FireControl()
boresight = Boresight()
sentry = Sentry()

# Init camera. In dev mode the webcam can't move, so view a window that the
# virtual servos slide around (closes the tracking loop on a laptop).
camera = VirtualPanTiltCamera(turret) if DEV_MODE else Camera()
camera.start()


def publish_detections(payload: dict) -> None:
    """Called from the tracker thread after every processed frame: runs the
    sentry, then broadcasts the frame to drive the UI overlay."""
    if fire_control.snapshot()['sentry']:
        if sentry.update(payload, boresight.point()):
            fire(sentry_shot=True)
        payload['sentry'] = sentry.state
    else:
        sentry.reset()
        payload['sentry'] = None
    socketio.emit('detections', payload, namespace='/control')


def tracker_fault() -> None:
    """Called from the tracker thread when its loop died of an error (it has
    already marked itself stopped). Something is wrong, so go SAFE, and tell
    every client it's back in manual."""
    print("[Server] Tracker fault: tracking off, SAFE")
    fire_control.arm(False)
    sentry.reset()
    broadcast_status()


# Init tracker
tracker = Tracker(camera, turret, on_update=publish_detections, boresight=boresight.point,
                  on_fault=tracker_fault)


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/video_feed')
def video_feed():
    # Keep the kernel's send buffer for this viewer small. The stream already
    # skips to the newest frame when a viewer can't keep up, but every frame
    # handed to the kernel is still delivered in order, however old it is by then.
    sock = request.environ.get('werkzeug.socket')
    if sock is not None and STREAM_SEND_BUFFER:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, STREAM_SEND_BUFFER)
    return Response(camera.generate_mjpeg(),
                    mimetype='multipart/x-mixed-replace; boundary=frame')


def status_payload() -> dict:
    return {
        'tracking': tracker.is_active(),
        'camera': camera.is_live(),
        'boresight': list(boresight.point()),
        **fire_control.snapshot(),
    }


def broadcast_status() -> None:
    socketio.emit('status', status_payload(), namespace='/control')


def fire(sentry_shot: bool = False, sid: str | None = None) -> None:
    reason = fire_control.check(sentry=sentry_shot)
    if reason is None and not turret.fire():
        reason = CYCLING
    if reason is not None:
        if reason == SAFE:
            # check() may have just applied the arm timeout; resync every client
            broadcast_status()
        if sid is not None:
            # Only the client that pressed fire hears why nothing happened
            emit('fire_blocked', {'reason': reason}, to=sid, namespace='/control')
        return
    fire_control.record_shot()
    snap = fire_control.snapshot()
    # Every client flashes, counts, and grabs a kill-cam frame; cycle_ms
    # drives the fire button's cooldown ring
    socketio.emit('fired', {
        'shots': snap['shots'],
        'rounds': snap['rounds'],
        'sentry': sentry_shot,
        'cycle_ms': round((TRIGGER_FIRE_DURATION + TRIGGER_DEBOUNCE) * 1000),
    }, namespace='/control')


@socketio.on('control', namespace='/control')
def handle_control(message):
    data = message['data']
    fire_control.touch()

    if 'position' in data:
        if not tracker.is_active():
            x = data['position'][0]
            y = data['position'][1]
            turret.set_position(x, y)
    elif 'A' in data:
        fire(sid=request.sid)


@socketio.on('aim_at', namespace='/control')
def handle_aim_at(message: dict) -> None:
    """Click-to-aim: {point: [fx, fy]} as 0..1 fractions of the video.
    Turns so the clicked spot lands on the boresight, where darts go."""
    fire_control.touch()
    if tracker.is_active():
        return
    frame = camera.get_frame()
    if frame is None:
        return
    h, w = frame.shape[:2]
    fx, fy = (min(1.0, max(0.0, v)) for v in message['point'])
    bx, by = boresight.point()
    turret.aim_at(fx - bx + 0.5, fy - by + 0.5, h / w)


@socketio.on('arm', namespace='/control')
def handle_arm(message: dict) -> None:
    on = bool(message.get('armed'))
    print(f"[Server] {'ARMED' if on else 'SAFE'} by {request.sid}")
    fire_control.arm(on, by=request.sid)
    if not on:
        sentry.reset()
    broadcast_status()


@socketio.on('reload', namespace='/control')
def handle_reload() -> None:
    fire_control.reload()
    broadcast_status()


@socketio.on('sentry', namespace='/control')
def handle_sentry(message: dict) -> None:
    # Sentry only makes sense while tracking; FireControl also requires armed
    on = fire_control.set_sentry(bool(message.get('enabled')) and tracker.is_active(), by=request.sid)
    sentry.reset()
    print(f"[Server] Sentry {'ON' if on else 'OFF'}")
    broadcast_status()


@socketio.on('boresight', namespace='/control')
def handle_boresight(message: dict) -> None:
    """{point: [fx, fy]} where a dart hit in the video, or {reset: true}."""
    fire_control.touch()
    if message.get('reset'):
        boresight.reset()
    else:
        boresight.set(*message['point'])
    print(f"[Server] Boresight {boresight.point()}")
    broadcast_status()


@socketio.on('ping_check', namespace='/control')
def handle_ping_check() -> bool:
    # The return value goes back as the ack; the client times the round trip
    return True


def telemetry_loop() -> None:
    """Broadcast where the turret is pointing, so every client's HUD and aim pad
    follow moves made by the tracker, click-to-aim, or another client. Also
    runs the arm timeout and reports the camera coming and going."""
    last = None
    last_status = 0.0
    last_camera = None
    while True:
        socketio.sleep(1.0 / TELEMETRY_HZ)
        try:
            last, last_status, last_camera = _telemetry_tick(last, last_status, last_camera)
        except Exception as e:
            # This loop runs the auto-safe timeout; it must not die quietly
            print(f"[Server] Telemetry loop error: {e}")


def _telemetry_tick(last: dict | None, last_status: float,
                    last_camera: bool | None) -> tuple[dict | None, float, bool]:
    """One telemetry pass: position broadcast, auto-safe timeout, camera health, status refresh."""
    snap = turret.telemetry()
    if snap != last:
        socketio.emit('turret', snap, namespace='/control')
        last = snap
    now = time.monotonic()
    live = camera.is_live()
    if fire_control.expire():
        print("[Server] Auto-disarmed after idle timeout")
        sentry.reset()
        broadcast_status()
    elif live != last_camera:
        # A browser keeps showing the last MJPEG frame when the stream stalls,
        # so a dead camera looked live. Clients show "No signal" from this.
        print(f"[Server] Camera {'live' if live else 'lost'}")
        broadcast_status()
    elif fire_control.snapshot()['armed'] and now - last_status > STATUS_REFRESH:
        broadcast_status()
        last_status = now
    return last, last_status, live


# Connected clients. When the last one leaves, nobody is watching the turret.
clients: set[str] = set()
clients_lock = threading.Lock()


@socketio.on('connect', namespace='/control')
def handle_connect(auth=None):
    with clients_lock:
        clients.add(request.sid)
    emit('status', status_payload())
    # The broadcast loop only sends changes, so a new client needs the current state
    emit('turret', turret.telemetry())


@socketio.on('disconnect', namespace='/control')
def handle_disconnect(*args) -> None:
    with clients_lock:
        clients.discard(request.sid)
        empty = not clients
    if empty:
        # No one can see what it's doing: stop tracking and make it safe
        print("[Server] Last client left: tracking off, SAFE")
        tracker.stop()
        fire_control.arm(False)
        sentry.reset()
    elif fire_control.client_left(request.sid):
        # Others are still connected, but the one who armed it (or switched
        # sentry on) is gone, and a tab open elsewhere isn't supervision
        what = 'sentry off' if fire_control.snapshot()['armed'] else 'SAFE'
        print(f"[Server] {request.sid} left: {what}")
        sentry.reset()
        broadcast_status()


@socketio.on('tracking', namespace='/control')
def handle_tracking(message):
    print(f"[Server] Tracking event received: {message}")
    fire_control.touch()
    enabled = message.get('enabled', False)
    if enabled:
        # Fresh start, sentry off: a sentry-on racing a tracking-off could leave
        # the flag set, and the next Auto-track would start auto-firing
        fire_control.set_sentry(False)
        sentry.reset()
        tracker.start()
    else:
        tracker.stop()
        fire_control.set_sentry(False)
        sentry.reset()
    # Broadcast so every open client's toggle stays in sync
    broadcast_status()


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
