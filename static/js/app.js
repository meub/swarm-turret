var socket_control = io.connect('http://' + location.host + '/control');

// --- Connection status ---
var outputDesktop = document.getElementById('output-desktop');
var outputMobile = document.getElementById('output-mobile');

setInterval(function () {
    var text = socket_control.connected ? 'Connected' : 'Connecting';
    outputDesktop.textContent = 'Desktop: ' + text;
    outputMobile.textContent = 'Mobile: ' + text;
}, 1000);

// --- Detection overlay (drawn over the video while tracking) ---
var OVERLAY_BOX_COLOR = 'rgba(128, 255, 128, 0.7)';
var OVERLAY_TARGET_COLOR = '#ff4040';
var videoFeed = document.getElementById('video-feed');
var overlay = document.getElementById('overlay-canvas');
var overlayCtx = overlay.getContext('2d');
var trackingActive = false;

function clearOverlay() {
    overlayCtx.clearRect(0, 0, overlay.width, overlay.height);
}

function drawDetections(d) {
    // Cover the video exactly. CSS stretches the video differently on desktop and
    // mobile, so the server sends boxes as 0..1 fractions of the frame.
    overlay.style.left = videoFeed.offsetLeft + 'px';
    overlay.style.top = videoFeed.offsetTop + 'px';
    var w = overlay.width = videoFeed.clientWidth;   // resizing also clears the canvas
    var h = overlay.height = videoFeed.clientHeight;
    var ctx = overlayCtx;

    ctx.lineWidth = 1;
    ctx.strokeStyle = OVERLAY_BOX_COLOR;
    d.boxes.forEach(function (b) {
        ctx.strokeRect(b[0] * w, b[1] * h, b[2] * w, b[3] * h);
    });

    if (d.target) {
        ctx.lineWidth = 2;
        ctx.strokeStyle = OVERLAY_TARGET_COLOR;
        ctx.strokeRect(d.target[0] * w, d.target[1] * h, d.target[2] * w, d.target[3] * h);
    }

    if (d.aim) {
        // Error vector: frame center to aim point
        var ax = d.aim[0] * w;
        var ay = d.aim[1] * h;
        ctx.strokeStyle = OVERLAY_TARGET_COLOR;
        ctx.beginPath();
        ctx.moveTo(w / 2, h / 2);
        ctx.lineTo(ax, ay);
        ctx.stroke();
        ctx.fillStyle = OVERLAY_TARGET_COLOR;
        ctx.beginPath();
        ctx.arc(ax, ay, 4, 0, Math.PI * 2);
        ctx.fill();
    }

    ctx.font = '14px Inconsolata, monospace';
    ctx.fillStyle = OVERLAY_BOX_COLOR;
    ctx.fillText(d.state.toUpperCase() + '  ' + d.detect_ms + 'ms', 8, 18);
}

socket_control.on('detections', function (d) {
    // Ignore frames still in flight after tracking was turned off
    if (trackingActive) drawDetections(d);
});

// --- Tracking toggle ---
var trackingCheckbox = document.getElementById('tracking-checkbox');
var trackingStatus = document.getElementById('tracking-status');

trackingCheckbox.addEventListener('change', function () {
    console.log('Tracking toggle:', trackingCheckbox.checked);
    socket_control.emit('tracking', { enabled: trackingCheckbox.checked });
});

socket_control.on('connect', function () {
    console.log('Socket connected to /control');
});

socket_control.on('tracking_status', function (data) {
    trackingCheckbox.checked = data.active;
    trackingStatus.textContent = 'Tracking: ' + (data.active ? 'ON' : 'OFF');
    trackingActive = data.active;
    if (!data.active) clearOverlay();
});

// --- Detect mobile ---
var isMobile = /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini/i.test(navigator.userAgent);

if (isMobile) {

    // Fire button
    var fireBtn = document.getElementById('button');
    fireBtn.addEventListener('touchstart', function (evt) {
        // volatile: a press while disconnected is dropped, not fired late on reconnect
        socket_control.volatile.emit('control', { data: { A: 1 } });
        evt.preventDefault();
    });

    // Joystick
    new Joystick('joystick-section');

} else {

    // --- Desktop mode ---
    var CANVAS_SIZE = 100;
    var SPEED = 2;
    var FRICTION = 0.69;
    var COORD_MAX = 300;
    var keys = {};

    var canvas = document.getElementById('canvas');
    var ctx = canvas.getContext('2d');
    canvas.width = CANVAS_SIZE;
    canvas.height = CANVAS_SIZE;

    var camera = { x: 150, y: 150, velX: 0, velY: 0 };

    var coordsX = document.getElementById('coords-x');
    var coordsY = document.getElementById('coords-y');

    function convertRatio(x, y, oldMin, oldMax, newMin, newMax) {
        var nx = ((x - oldMin) / (oldMax - oldMin)) * (newMax - newMin) + newMin;
        var ny = ((y - oldMin) / (oldMax - oldMin)) * (newMax - newMin) + newMin;
        return [Number(nx.toFixed(4)), Number(ny.toFixed(5))];
    }

    // Only send when the position changes. Sending every frame meant an idle tab
    // overrode other clients and snapped the turret back when tracking stopped.
    var lastSent = convertRatio(camera.x, camera.y, 0, COORD_MAX, -1, 1);

    // Server sends the turret's real position on (re)connect and whenever
    // tracking toggles; move the dot there so the next keypress starts from it
    socket_control.on('tracking_status', function (data) {
        var p = convertRatio(data.position[0], data.position[1], -1, 1, 0, COORD_MAX);
        camera.x = p[0];
        camera.y = p[1];
        camera.velX = 0;
        camera.velY = 0;
        lastSent = convertRatio(camera.x, camera.y, 0, COORD_MAX, -1, 1);
    });

    function update() {
        if (keys['w']) { if (camera.velY < SPEED) camera.velY++; }
        if (keys['s']) { if (camera.velY > -SPEED) camera.velY--; }
        if (keys['a']) { if (camera.velX > -SPEED) camera.velX--; }
        if (keys['d']) { if (camera.velX < SPEED) camera.velX++; }

        // Apply friction
        camera.velX *= FRICTION;
        camera.velY *= FRICTION;
        camera.x += camera.velX;
        camera.y += camera.velY;

        // Clamp
        if (camera.x > COORD_MAX) camera.x = COORD_MAX;
        if (camera.x < 0) camera.x = 0;
        if (camera.y > COORD_MAX) camera.y = COORD_MAX;
        if (camera.y < 0) camera.y = 0;

        // Convert to servo range and emit
        var coords = convertRatio(camera.x, camera.y, 0, COORD_MAX, -1, 1);
        if (coords[0] !== lastSent[0] || coords[1] !== lastSent[1]) {
            // volatile: drop while disconnected; the reconnect resync covers the gap
            socket_control.volatile.emit('control', { data: { position: coords } });
            lastSent = coords;
        }

        // Draw canvas dot
        ctx.clearRect(0, 0, CANVAS_SIZE, CANVAS_SIZE);
        var display = convertRatio(camera.x, camera.y, 0, COORD_MAX, 0, CANVAS_SIZE);
        ctx.fillStyle = 'red';
        ctx.beginPath();
        ctx.arc(display[0], display[1], 5, 0, Math.PI * 2);
        ctx.fill();

        // Update coordinate display
        coordsX.textContent = 'X: ' + camera.x.toFixed(3);
        coordsY.textContent = 'Y: ' + camera.y.toFixed(3);

        requestAnimationFrame(update);
    }

    requestAnimationFrame(update);

    window.addEventListener('keydown', function (e) {
        keys[e.key] = true;
    });

    window.addEventListener('keyup', function (e) {
        keys[e.key] = false;
        if (e.key === ' ') {
            socket_control.volatile.emit('control', { data: { A: 1 } });
            e.preventDefault();
        }
    });
}

// --- Joystick (vanilla JS) ---
function Joystick(divId) {
    var container = document.getElementById(divId);
    var radius = 50;
    var sx = -1;
    var sy = -1;

    // Create base
    var base = document.createElement('div');
    base.className = 'joystick_base';
    base.style.width = (radius * 2) + 'px';
    base.style.height = (radius * 2) + 'px';
    base.style.display = 'none';
    document.body.appendChild(base);

    // Create nip
    var nip = document.createElement('div');
    nip.className = 'joystick_nip';
    nip.style.display = 'none';
    document.body.appendChild(nip);

    function onMove(evt) {
        // targetTouches, not touches: touches[0] can be a thumb resting on Fire
        var touch = evt.targetTouches[0];
        var rect = container.getBoundingClientRect();
        var x = touch.clientX - rect.left;
        var y = touch.clientY - rect.top;

        // Check bounds
        if (touch.clientX < rect.left || touch.clientX > rect.right ||
            touch.clientY < rect.top || touch.clientY > rect.bottom) {
            return;
        }

        if (sx === -1) {
            // Start
            sx = x;
            sy = y;
            base.style.display = 'block';
            base.style.top = (sy - radius + rect.top) + 'px';
            base.style.left = (sx - radius + rect.left) + 'px';
            nip.style.display = 'block';
        }

        // Move nip if within radius
        if (Math.sqrt(Math.pow(x - sx, 2) + Math.pow(y - sy, 2)) < radius) {
            nip.style.top = (y - 25 + rect.top) + 'px';
            nip.style.left = (x - 25 + rect.left) + 'px';
        }

        var data = { position: [(x - sx) / radius, (y - sy) / radius] };
        socket_control.volatile.emit('control', { data: data });
        evt.preventDefault();
    }

    function onEnd(evt) {
        sx = -1;
        sy = -1;
        base.style.display = 'none';
        nip.style.display = 'none';
        socket_control.volatile.emit('control', { data: { position: [0.0, 0.0] } });
        evt.preventDefault();
    }

    container.addEventListener('touchstart', onMove);
    container.addEventListener('touchmove', onMove);
    container.addEventListener('touchend', onEnd);

    // Prevent context menu
    container.addEventListener('contextmenu', function (evt) {
        evt.preventDefault();
    });
}
