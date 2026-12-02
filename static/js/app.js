// SwarmTurret client. The server owns the turret; this page owns one aim target
// (-1..1 per axis, +x = right, +y = up) that every input device steers.

// --- Tuning ---
var AIM_RATE = 0.9;          // full-stick speed, in -1..1 units per second
var FINE_SCALE = 0.25;       // speed multiplier while Shift / gamepad LB is held
var VEL_SMOOTHING = 20;      // per second; how quickly speed follows input. The server's accel limit does
                             // most of the softening; lower this and stops coast past where you let go
var STICK_DEADZONE = 0.15;   // gamepad stick
var JOY_RADIUS = 60;         // px of thumb travel for full speed
var EMIT_INTERVAL_MS = 33;   // max aim update rate to the server
var ADOPT_AFTER_MS = 400;    // after this long without local input, follow the server's target
var PING_INTERVAL_MS = 2000;
var KILLCAM_MAX = 12;
var KILLCAM_DELAY_MS = 120;  // grab the frame just after the trigger pulls
var GAMEPAD_PRESS_MS = 90;   // how long the on-screen button stays down for a gamepad shot
var TOAST_MS = 2200;
var LOW_ROUNDS = 2;          // magazine turns amber at this many darts left
var PIPS_PER_ROW = 12;       // magazine pips wrap into even rows beyond this

var BOX_COLOR = 'rgba(56, 225, 192, 0.8)';
var TARGET_COLOR = '#ff5a36';

var socket = io('/control');

// --- Elements ---
function $(id) { return document.getElementById(id); }
var stage = $('stage');
var video = $('video-feed');
var overlay = $('overlay-canvas');
var overlayCtx = overlay.getContext('2d');
var aimPad = $('aim-pad');
var aimDot = $('aim-dot');
var aimTarget = $('aim-target');
var joystick = $('joystick');
var joyNip = $('joystick-nip');
var fireBtn = $('fire-btn');
var cooldownRing = $('cooldown-ring');
var killStrip = $('killcam-strip');
var modeButtons = document.querySelectorAll('.segmented button');

// --- State ---
var aim = { x: 0, y: 0 };
var vel = { x: 0, y: 0 };
var lastSent = null;
var lastEmitAt = 0;
var lastLocalInput = 0;
var tracking = false;
var keys = {};
var joy = { x: 0, y: 0, id: null, ox: 0, oy: 0 };
var padDrag = null;
var gamepadPrev = {};
var armed = false;           // server-owned; mirrored from 'status'
var magazineSize = 0;
var boresightPt = [0.5, 0.5];
var calibrating = false;
var disarmAt = null;         // performance.now() deadline of the auto-safe timer
var cameraLive = true;       // server-owned ('status'): frames are arriving from the camera
var videoFailed = false;     // the <img> request itself errored

function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
function now() { return performance.now(); }

// --- Connection + ping ---
function setLink(state, text) {
    var pill = $('link-pill');
    pill.classList.toggle('ok', state === 'ok');
    pill.classList.toggle('bad', state === 'bad');
    $('link-text').textContent = text;
}

var everDisconnected = false;
socket.on('connect', function () {
    setLink('ok', 'Online');
    if (everDisconnected) {
        // The MJPEG stream dies with the server; restart it
        video.src = '/video_feed?t=' + Date.now();
    }
    updateSignal();
});
socket.on('disconnect', function () {
    everDisconnected = true;
    setLink('bad', 'Offline');
    updateSignal();
});

setInterval(function () {
    if (!socket.connected) return;
    var t0 = now();
    socket.timeout(PING_INTERVAL_MS).emit('ping_check', function (err) {
        if (err) setLink('bad', 'Slow link');
        else setLink('ok', Math.round(now() - t0) + ' ms');
    });
}, PING_INTERVAL_MS);

// --- Video sizing ---
// The stage takes the stream's real aspect ratio, so the image fills it exactly
// and overlay / click fractions map 1:1 to the camera frame.
(function watchVideoSize() {
    if (video.naturalWidth > 0) {
        stage.style.aspectRatio = video.naturalWidth + ' / ' + video.naturalHeight;
        videoFailed = false;
        updateSignal();
    }
    setTimeout(watchVideoSize, 1000);
})();
video.addEventListener('error', function () { videoFailed = true; updateSignal(); });

// The browser keeps showing the last MJPEG frame when the stream stalls, so a
// dead camera or a dropped link looked live. The server says whether frames are
// arriving; a lost link counts too (not before the first connect, or every page
// load would flash "No signal").
function updateSignal() {
    var linkLost = everDisconnected && !socket.connected;
    stage.classList.toggle('no-signal', videoFailed || !cameraLive || linkLost);
}

function sizeOverlay() {
    var dpr = window.devicePixelRatio || 1;
    var w = Math.round(overlay.clientWidth * dpr);
    var h = Math.round(overlay.clientHeight * dpr);
    if (overlay.width !== w || overlay.height !== h) {
        overlay.width = w;
        overlay.height = h;
    }
    overlayCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { w: overlay.clientWidth, h: overlay.clientHeight };
}

// --- Telemetry: where the turret is ---
socket.on('turret', function (t) {
    $('pan-readout').textContent = (t.pan >= 0 ? '+' : '') + t.pan.toFixed(1) + '°';
    $('tilt-readout').textContent = (t.tilt >= 0 ? '+' : '') + t.tilt.toFixed(1) + '°';
    placeOnPad(aimTarget, t.actual[0], t.actual[1]);
    // Follow moves made elsewhere (tracker, click-to-aim, another client) unless
    // this page is being steered right now
    if (now() - lastLocalInput > ADOPT_AFTER_MS) {
        aim.x = t.target[0];
        aim.y = t.target[1];
        vel.x = vel.y = 0;
        lastSent = [aim.x, aim.y];
    }
});

function placeOnPad(el, x, y) {
    el.style.left = ((x + 1) / 2 * 100) + '%';
    el.style.top = ((1 - y) / 2 * 100) + '%';
}

// Commands that change turret state. Plain socket.emit queues while offline and
// replays on reconnect, so a tap on the cover during a dropout would arm the
// turret minutes later with nobody pressing anything. Drop them instead.
function command(event, data) {
    if (!socket.connected) {
        showToast('Offline: not sent');
        return false;
    }
    if (data === undefined) socket.emit(event);
    else socket.emit(event, data);
    return true;
}

// --- Mode (manual / auto-track) ---
function setTracking(on) {
    command('tracking', { enabled: on });
}

modeButtons.forEach(function (b) {
    b.addEventListener('click', function () { setTracking(b.dataset.mode === 'track'); });
});

socket.on('status', function (s) {
    tracking = s.tracking;
    $('shots-count').textContent = s.shots;
    modeButtons.forEach(function (b) {
        b.classList.toggle('active', (b.dataset.mode === 'track') === tracking);
    });
    stage.classList.toggle('tracking', tracking);
    $('mode-chip').textContent = tracking ? 'Auto-track' : 'Manual';
    $('mode-note').textContent = tracking
        ? 'Following the person in view. Fire still works.'
        : 'Click the video to aim there.';
    if (!tracking) clearDetections();
    cameraLive = s.camera;
    updateSignal();

    // Arm switch
    armed = s.armed;
    fireCard.classList.toggle('armed', armed);
    $('arm-state').textContent = armed ? 'Armed' : 'Safe';
    $('arm-chip').textContent = armed ? 'Armed' : 'Safe';
    $('arm-chip').classList.toggle('armed', armed);
    $('safe-btn').hidden = !armed;
    safetyCover.tabIndex = armed ? -1 : 0;
    disarmAt = armed && s.disarm_in != null ? now() + s.disarm_in * 1000 : null;
    updateArmTimer();

    // Sentry: only offered while tracking, only switchable while armed
    $('sentry-row').hidden = !tracking;
    sentrySwitch.checked = s.sentry;
    sentrySwitch.disabled = !armed;
    $('sentry-row').classList.toggle('disabled', !armed);
    $('sentry-hint').textContent = armed ? 'fires on its own when locked' : 'arm first';
    $('sentry-chip').hidden = !s.sentry;

    magazineSize = s.magazine;
    renderMagazine(s.rounds);
    setBoresight(s.boresight);
});

// --- Arm / safe ---
var fireCard = document.querySelector('.fire-card');
var safetyCover = $('safety-cover');
var sentrySwitch = $('sentry-switch');

safetyCover.addEventListener('click', function () {
    playClick('up');
    command('arm', { armed: true });
});
$('safe-btn').addEventListener('click', function () { command('arm', { armed: false }); });
sentrySwitch.addEventListener('change', function () {
    var want = sentrySwitch.checked;
    sentrySwitch.checked = !want;  // the server's status broadcast sets the real state
    command('sentry', { enabled: want });
});

function updateArmTimer() {
    var t = $('arm-timer');
    if (disarmAt === null) { t.textContent = ''; return; }
    var left = Math.max(0, Math.round((disarmAt - now()) / 1000));
    t.textContent = 'auto-safe ' + Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0');
}
setInterval(updateArmTimer, 1000);

function showToast(text) {
    var t = $('toast');
    t.textContent = text;
    t.classList.add('show');
    clearTimeout(showToast.timer);
    showToast.timer = setTimeout(function () { t.classList.remove('show'); }, TOAST_MS);
}

socket.on('fire_blocked', function (b) {
    if (b.reason === 'safe') {
        restartAnimation(safetyCover, 'nudge');
        showToast('Safe: lift the cover to arm');
    } else if (b.reason === 'empty') {
        showToast('Magazine empty: reload');
    }
    // 'cycling' already got the dud animation on press
});

// --- Magazine ---
function renderMagazine(rounds) {
    var pips = $('mag-pips');
    if (pips.children.length !== magazineSize) {
        pips.innerHTML = '';
        for (var i = 0; i < magazineSize; i++) pips.appendChild(document.createElement('i'));
        // One row up to PIPS_PER_ROW, then even rows (20 -> 2 x 10, not 16 + 4)
        var rows = Math.ceil(magazineSize / PIPS_PER_ROW);
        pips.style.setProperty('--pip-cols', Math.ceil(magazineSize / rows));
    }
    for (var j = 0; j < pips.children.length; j++) pips.children[j].classList.toggle('spent', j >= rounds);
    var mag = document.querySelector('.magazine');
    mag.classList.toggle('low', rounds > 0 && rounds <= LOW_ROUNDS);
    mag.classList.toggle('empty', rounds === 0);
    $('mag-count').textContent = rounds === 0 ? 'EMPTY' : rounds + ' / ' + magazineSize;
}

function reload() {
    if (command('reload')) showToast('Reloaded');
}
$('reload-btn').addEventListener('click', reload);

// --- Boresight: where darts actually land in the view ---
function setBoresight(p) {
    boresightPt = p;
    stage.style.setProperty('--bs-x', (p[0] * 100) + '%');
    stage.style.setProperty('--bs-y', (p[1] * 100) + '%');
    var dx = (p[0] - 0.5) * 100, dy = (p[1] - 0.5) * 100;
    $('boresight-value').textContent = Math.abs(dx) < 0.2 && Math.abs(dy) < 0.2
        ? 'centered'
        : (dx >= 0 ? '+' : '') + dx.toFixed(1) + '%, ' + (dy >= 0 ? '+' : '') + dy.toFixed(1) + '%';
}

function setCalibrating(on) {
    calibrating = on;
    stage.classList.toggle('calibrating', on);
    $('calib-banner').hidden = !on;
    $('calib-btn').textContent = on ? 'Cancel' : 'Calibrate';
}
$('calib-btn').addEventListener('click', function () { setCalibrating(!calibrating); });
$('calib-reset').addEventListener('click', function () {
    setCalibrating(false);
    command('boresight', { reset: true });
});

// --- Detection overlay ---
function clearDetections() {
    var s = sizeOverlay();
    overlayCtx.clearRect(0, 0, s.w, s.h);
    stage.classList.remove('locked');
    $('track-readout').textContent = '';
}

function cornerBox(ctx, x, y, w, h, len) {
    // Corner brackets read better over video than a full rectangle
    len = Math.min(len, w / 3, h / 3);
    ctx.beginPath();
    ctx.moveTo(x, y + len); ctx.lineTo(x, y); ctx.lineTo(x + len, y);
    ctx.moveTo(x + w - len, y); ctx.lineTo(x + w, y); ctx.lineTo(x + w, y + len);
    ctx.moveTo(x + w, y + h - len); ctx.lineTo(x + w, y + h); ctx.lineTo(x + w - len, y + h);
    ctx.moveTo(x + len, y + h); ctx.lineTo(x, y + h); ctx.lineTo(x, y + h - len);
    ctx.stroke();
}

socket.on('detections', function (d) {
    if (!tracking) return;  // frames still in flight after tracking turned off
    var s = sizeOverlay();
    var w = s.w, h = s.h, ctx = overlayCtx;
    ctx.clearRect(0, 0, w, h);

    ctx.lineWidth = 1.5;
    ctx.strokeStyle = BOX_COLOR;
    d.boxes.forEach(function (b) { cornerBox(ctx, b[0] * w, b[1] * h, b[2] * w, b[3] * h, 14); });

    if (d.target) {
        ctx.lineWidth = 2.5;
        ctx.strokeStyle = TARGET_COLOR;
        cornerBox(ctx, d.target[0] * w, d.target[1] * h, d.target[2] * w, d.target[3] * h, 22);
    }
    if (d.aim) {
        var ax = d.aim[0] * w, ay = d.aim[1] * h;
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = TARGET_COLOR;
        ctx.beginPath();
        ctx.moveTo(boresightPt[0] * w, boresightPt[1] * h);
        ctx.lineTo(ax, ay);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = TARGET_COLOR;
        ctx.beginPath();
        ctx.arc(ax, ay, 4, 0, Math.PI * 2);
        ctx.fill();
    }

    stage.classList.toggle('locked', d.state === 'locked');
    $('track-readout').textContent = d.state + ' · ' + d.detect_ms + ' ms';
    var chip = $('sentry-chip');
    chip.textContent = d.sentry && d.sentry !== 'idle' ? 'Sentry · ' + d.sentry : 'Sentry';
    chip.classList.toggle('acquiring', d.sentry === 'acquiring');
    chip.classList.toggle('cooldown', d.sentry === 'cooldown');
});

// --- Fire ---
function fire() {
    // volatile: a press while disconnected is dropped, not fired late on reconnect
    socket.volatile.emit('control', { data: { A: 1 } });
}

// One press/release path for mouse, touch, Space and gamepad, so the button
// sinks, clicks and buzzes the same way whatever fired it
function pressFire() {
    if (!armed) {
        // The cover is down: don't send a shot the server would refuse anyway
        restartAnimation(safetyCover, 'nudge');
        playClick('dud');
        showToast('Safe: lift the cover to arm');
        return;
    }
    if (fireBtn.classList.contains('pressed')) return;
    fireBtn.classList.add('pressed');
    if (fireBtn.classList.contains('cooling')) {
        // The trigger is still cycling and will drop this press: say so
        restartAnimation(fireBtn, 'dud');
        playClick('dud');
        buzz(8);
    } else {
        playClick('down');
        buzz(14);
    }
    fire();
}

function releaseFire() {
    if (!fireBtn.classList.contains('pressed')) return;
    fireBtn.classList.remove('pressed');
    playClick('up');
}

fireBtn.addEventListener('pointerdown', function (e) {
    e.preventDefault();
    fireBtn.setPointerCapture(e.pointerId);  // release fires even if the finger slides off
    pressFire();
});
fireBtn.addEventListener('pointerup', releaseFire);
fireBtn.addEventListener('pointercancel', releaseFire);
fireBtn.addEventListener('contextmenu', function (e) { e.preventDefault(); });

function buzz(ms) {
    if (navigator.vibrate && navigator.userActivation && navigator.userActivation.hasBeenActive) navigator.vibrate(ms);
}

// --- Button sound (synthesized; no audio files) ---
var soundToggle = $('sound-toggle');
var soundOn = true;
try { soundOn = localStorage.getItem('swarm-sound') !== 'off'; } catch (e) { /* storage blocked */ }
soundToggle.setAttribute('aria-pressed', String(soundOn));
soundToggle.addEventListener('click', function () {
    soundOn = !soundOn;
    soundToggle.setAttribute('aria-pressed', String(soundOn));
    try { localStorage.setItem('swarm-sound', soundOn ? 'on' : 'off'); } catch (e) { /* storage blocked */ }
});

var audio = null;
function playClick(kind) {
    if (!soundOn) return;
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    if (!audio) {
        try { audio = new AC(); } catch (e) { return; }
    }
    if (audio.state === 'suspended') audio.resume();
    var t = audio.currentTime;
    // kind: [noise filter Hz, noise gain, thump start Hz, thump gain, length s]
    var p = {
        down: [2400, 0.5, 150, 0.9, 0.09],   // heavy clack as the cap bottoms out
        up:   [4200, 0.18, 0, 0, 0.03],      // light tick on the way back up
        dud:  [700, 0.25, 90, 0.5, 0.07],    // dull thud: pressed during cooldown
    }[kind];

    var len = Math.ceil(audio.sampleRate * p[4]);
    var buf = audio.createBuffer(1, len, audio.sampleRate);
    var data = buf.getChannelData(0);
    for (var i = 0; i < len; i++) data[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, 6);
    var noise = audio.createBufferSource();
    noise.buffer = buf;
    var bp = audio.createBiquadFilter();
    bp.type = 'bandpass';
    bp.frequency.value = p[0];
    bp.Q.value = 1.2;
    var ng = audio.createGain();
    ng.gain.value = p[1];
    noise.connect(bp).connect(ng).connect(audio.destination);
    noise.start(t);

    if (p[2]) {
        var osc = audio.createOscillator();
        var og = audio.createGain();
        osc.frequency.setValueAtTime(p[2], t);
        osc.frequency.exponentialRampToValueAtTime(p[2] * 0.4, t + p[4]);
        og.gain.setValueAtTime(p[3], t);
        og.gain.exponentialRampToValueAtTime(0.001, t + p[4]);
        osc.connect(og).connect(audio.destination);
        osc.start(t);
        osc.stop(t + p[4]);
    }
}

function restartAnimation(el, cls) {
    el.classList.remove(cls);
    void el.offsetWidth;  // reflow so the animation plays again
    el.classList.add(cls);
}

socket.on('fired', function (f) {
    $('shots-count').textContent = f.shots;
    renderMagazine(f.rounds);
    if (f.sentry) showToast('Sentry fired');
    restartAnimation(stage, 'firing');
    restartAnimation(fireBtn, 'lit');
    buzz(40);

    // Cooldown ring: the trigger ignores presses until its cycle finishes
    fireBtn.classList.add('cooling');
    cooldownRing.style.transition = 'none';
    cooldownRing.style.strokeDashoffset = '0';
    void cooldownRing.getBoundingClientRect();
    cooldownRing.style.transition = 'stroke-dashoffset ' + f.cycle_ms + 'ms linear';
    cooldownRing.style.strokeDashoffset = '289';
    setTimeout(function () { fireBtn.classList.remove('cooling'); }, f.cycle_ms);

    setTimeout(function () { grabKillCam(f.shots, f.sentry); }, KILLCAM_DELAY_MS);
});

// --- Kill cam ---
function grabKillCam(n, bySentry) {
    var w = video.naturalWidth, h = video.naturalHeight;
    if (!w) return;
    var c = document.createElement('canvas');
    c.width = w;
    c.height = h;
    var ctx = c.getContext('2d');
    var url;
    try {
        ctx.drawImage(video, 0, 0, w, h);
        // Stamp it like a gun camera
        // Reticle where the dart goes (the boresight), not the frame center
        var r = Math.round(h * 0.06);
        var cx = w * boresightPt[0], cy = h * boresightPt[1];
        ctx.strokeStyle = TARGET_COLOR;
        ctx.lineWidth = Math.max(2, h / 240);
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.moveTo(cx - r * 1.6, cy); ctx.lineTo(cx - r * 0.5, cy);
        ctx.moveTo(cx + r * 0.5, cy); ctx.lineTo(cx + r * 1.6, cy);
        ctx.moveTo(cx, cy - r * 1.6); ctx.lineTo(cx, cy - r * 0.5);
        ctx.moveTo(cx, cy + r * 0.5); ctx.lineTo(cx, cy + r * 1.6);
        ctx.stroke();
        var fs = Math.round(h / 20);
        ctx.font = '600 ' + fs + 'px ui-monospace, Menlo, monospace';
        ctx.fillStyle = 'rgba(0,0,0,0.55)';
        ctx.fillRect(0, h - fs * 1.8, w, fs * 1.8);
        ctx.fillStyle = '#fff';
        ctx.fillText((bySentry ? 'SENTRY ' : '') + 'SHOT #' + n + '   ' + new Date().toLocaleTimeString(), fs * 0.6, h - fs * 0.6);
        url = c.toDataURL('image/jpeg', 0.85);
    } catch (err) {
        return;  // some browsers can't draw an MJPEG <img>; skip the kill cam there
    }

    var empty = killStrip.querySelector('.empty');
    if (empty) empty.remove();
    var a = document.createElement('a');
    a.className = 'shot';
    a.href = url;
    a.download = 'swarmturret-shot-' + n + '.jpg';
    a.title = 'Download shot #' + n;
    a.innerHTML = '<img alt=""><span>#' + n + '</span>';
    a.querySelector('img').src = url;
    killStrip.prepend(a);
    while (killStrip.children.length > KILLCAM_MAX) killStrip.lastChild.remove();
}

// --- Click the video to aim there ---
var stageDown = null;
stage.addEventListener('pointerdown', function (e) { stageDown = { x: e.clientX, y: e.clientY }; });
stage.addEventListener('pointerup', function (e) {
    if (!stageDown || (tracking && !calibrating)) return;
    var moved = Math.hypot(e.clientX - stageDown.x, e.clientY - stageDown.y);
    stageDown = null;
    if (moved > 8) return;  // a drag or scroll, not a click
    var r = video.getBoundingClientRect();
    var fx = (e.clientX - r.left) / r.width;
    var fy = (e.clientY - r.top) / r.height;
    if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return;
    if (calibrating) {
        // This click marks where a dart landed: that's the new boresight
        setCalibrating(false);
        if (command('boresight', { point: [fx, fy] })) showToast('Boresight set');
        return;
    }
    command('aim_at', { point: [fx, fy] });

    var p = document.createElement('div');
    p.className = 'ping';
    p.style.left = (e.clientX - stage.getBoundingClientRect().left) + 'px';
    p.style.top = (e.clientY - stage.getBoundingClientRect().top) + 'px';
    stage.appendChild(p);
    setTimeout(function () { p.remove(); }, 700);
});

// --- Aim pad: drag to set the target directly ---
function padPoint(e) {
    var r = aimPad.getBoundingClientRect();
    aim.x = clamp((e.clientX - r.left) / r.width * 2 - 1, -1, 1);
    aim.y = clamp(1 - (e.clientY - r.top) / r.height * 2, -1, 1);
    vel.x = vel.y = 0;
    lastLocalInput = now();
}
aimPad.addEventListener('pointerdown', function (e) {
    if (tracking) return;
    padDrag = e.pointerId;
    aimPad.setPointerCapture(e.pointerId);
    padPoint(e);
});
aimPad.addEventListener('pointermove', function (e) { if (padDrag === e.pointerId) padPoint(e); });
aimPad.addEventListener('pointerup', function () { padDrag = null; });
aimPad.addEventListener('pointercancel', function () { padDrag = null; });

// --- Touch joystick: rate control ---
// Thumb offset sets turn speed and letting go holds position. It used to map the
// offset straight to an absolute angle (50 px spanned the whole range) and snap
// back to center on release, so every tremor of the thumb moved the turret.
joystick.addEventListener('pointerdown', function (e) {
    if (joy.id !== null) return;
    joy.id = e.pointerId;
    joy.ox = e.clientX;
    joy.oy = e.clientY;
    joystick.setPointerCapture(e.pointerId);
    joystick.classList.add('active');
    e.preventDefault();
});
joystick.addEventListener('pointermove', function (e) {
    if (e.pointerId !== joy.id) return;
    var dx = e.clientX - joy.ox, dy = e.clientY - joy.oy;
    var mag = Math.hypot(dx, dy);
    var k = mag > JOY_RADIUS ? JOY_RADIUS / mag : 1;
    joyNip.style.transform = 'translate(' + (dx * k * 0.75) + 'px,' + (dy * k * 0.75) + 'px)';
    var v = applyExpo(dx / JOY_RADIUS, -dy / JOY_RADIUS);
    joy.x = v.x;
    joy.y = v.y;
});
function joyEnd(e) {
    if (e.pointerId !== joy.id) return;
    joy.id = null;
    joy.x = joy.y = 0;
    joyNip.style.transform = '';
    joystick.classList.remove('active');
}
joystick.addEventListener('pointerup', joyEnd);
joystick.addEventListener('pointercancel', joyEnd);
joystick.addEventListener('contextmenu', function (e) { e.preventDefault(); });

// Squared response: small deflections give fine control, full deflection full speed
function applyExpo(x, y) {
    var mag = Math.min(1, Math.hypot(x, y));
    if (mag === 0) return { x: 0, y: 0 };
    var scale = (mag * mag) / Math.hypot(x, y);
    return { x: x * scale, y: y * scale };
}

// --- Keyboard ---
var KEY_DIRS = {
    KeyW: [0, 1], ArrowUp: [0, 1],
    KeyS: [0, -1], ArrowDown: [0, -1],
    KeyA: [-1, 0], ArrowLeft: [-1, 0],
    KeyD: [1, 0], ArrowRight: [1, 0],
};

window.addEventListener('keydown', function (e) {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    keys[e.code] = true;  // all keys, so Shift registers for fine aim
    if (KEY_DIRS[e.code]) e.preventDefault();
    if (e.repeat) return;
    if (e.code === 'Space') { pressFire(); e.preventDefault(); }
    if (e.code === 'KeyC') centerAim();
    if (e.code === 'KeyR') reload();
    if (e.code === 'Escape' && calibrating) setCalibrating(false);
    if (e.code === 'KeyT') setTracking(!tracking);
});
window.addEventListener('keyup', function (e) {
    keys[e.code] = false;
    if (e.code === 'Space') releaseFire();
});
window.addEventListener('blur', function () { keys = {}; releaseFire(); });

function centerAim() {
    if (tracking) return;
    aim.x = aim.y = 0;
    vel.x = vel.y = 0;
    lastLocalInput = now();
}

// --- Gamepad ---
window.addEventListener('gamepadconnected', function (e) {
    $('pad-status').textContent = e.gamepad.id.split('(')[0].trim() || 'Connected';
});
window.addEventListener('gamepaddisconnected', function () {
    $('pad-status').textContent = 'Not connected';
});

function readGamepad() {
    var pads = navigator.getGamepads ? navigator.getGamepads() : [];
    for (var i = 0; i < pads.length; i++) {
        var gp = pads[i];
        if (!gp) continue;
        var pressed = function (b) { return gp.buttons[b] && gp.buttons[b].pressed; };
        var edge = function (b) {
            var p = pressed(b), was = gamepadPrev[b];
            gamepadPrev[b] = p;
            return p && !was;
        };
        var a = edge(0), rt = edge(7);          // read both so each edge state updates
        if (a || rt) {                          // A / right trigger
            pressFire();
            setTimeout(releaseFire, GAMEPAD_PRESS_MS);
        }
        if (edge(3)) setTracking(!tracking);    // Y
        if (edge(1)) centerAim();               // B
        var x = gp.axes[0] || 0, y = -(gp.axes[1] || 0);
        var mag = Math.hypot(x, y);
        var v = mag < STICK_DEADZONE ? { x: 0, y: 0 }
            : applyExpo(x * (mag - STICK_DEADZONE) / (1 - STICK_DEADZONE) / mag,
                        y * (mag - STICK_DEADZONE) / (1 - STICK_DEADZONE) / mag);
        return { x: v.x, y: v.y, fine: pressed(4) || pressed(6) };
    }
    return { x: 0, y: 0, fine: false };
}

// --- Main loop: blend inputs into a smoothed velocity, integrate, send ---
var lastFrame = now();
function frame() {
    var t = now();
    var dt = Math.min(0.05, (t - lastFrame) / 1000);
    lastFrame = t;

    var gp = readGamepad();
    var want = { x: joy.x + gp.x, y: joy.y + gp.y };
    for (var code in KEY_DIRS) {
        if (keys[code]) { want.x += KEY_DIRS[code][0]; want.y += KEY_DIRS[code][1]; }
    }
    var wantMag = Math.hypot(want.x, want.y);
    if (wantMag > 1) { want.x /= wantMag; want.y /= wantMag; }
    if (keys.ShiftLeft || keys.ShiftRight || gp.fine) { want.x *= FINE_SCALE; want.y *= FINE_SCALE; }
    if (tracking) want.x = want.y = 0;

    // Ease speed toward the input so key taps don't start and stop the turret in one frame
    var a = Math.min(1, dt * VEL_SMOOTHING);
    vel.x += (want.x - vel.x) * a;
    vel.y += (want.y - vel.y) * a;
    if (Math.abs(vel.x) < 0.002 && want.x === 0) vel.x = 0;
    if (Math.abs(vel.y) < 0.002 && want.y === 0) vel.y = 0;

    if (vel.x || vel.y) {
        aim.x = clamp(aim.x + vel.x * AIM_RATE * dt, -1, 1);
        aim.y = clamp(aim.y + vel.y * AIM_RATE * dt, -1, 1);
        lastLocalInput = t;
    }

    // Send only on change: an idle tab must not override other clients or the tracker
    if (!tracking && t - lastEmitAt >= EMIT_INTERVAL_MS) {
        var coords = [Number(aim.x.toFixed(4)), Number(aim.y.toFixed(4))];
        if (!lastSent || coords[0] !== lastSent[0] || coords[1] !== lastSent[1]) {
            // volatile: drop while disconnected; telemetry resyncs on reconnect
            socket.volatile.emit('control', { data: { position: coords } });
            lastSent = coords;
            lastEmitAt = t;
        }
    }

    placeOnPad(aimDot, aim.x, aim.y);
    requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
