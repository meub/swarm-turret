import pytest

from config import (
    CAMERA_WIDTH, CAMERA_HEIGHT, CAMERA_HFOV_DEG,
    SERVO_X_MIN_ANGLE, SERVO_X_MAX_ANGLE, SERVO_Y_MIN_ANGLE, SERVO_Y_MAX_ANGLE,
    TRACKING_AIM_HEIGHT, TRACKING_DEAD_ZONE, TRACKING_SMOOTHING,
    SCAN_SPEED, SCAN_Y_SPEED, SCAN_Y_ANGLE,
)
from tracking.steering import (
    Steering, Box, LOCKED, SEARCHING, SCANNING, SCAN_AFTER, STICKY_FOR, MAX_SCAN_GAP,
)

W, H = CAMERA_WIDTH, CAMERA_HEIGHT
CENTER = (0.5, 0.5)
X_MID = (SERVO_X_MIN_ANGLE + SERVO_X_MAX_ANGLE) / 2
Y_MID = (SERVO_Y_MIN_ANGLE + SERVO_Y_MAX_ANGLE) / 2
POSE = (X_MID, Y_MID)
DT = 0.1  # s between frames


def box_at(aim_x: float, aim_y: float, w: int = 100, h: int = 200) -> Box:
    """A person box whose aim point (center mass) sits at (aim_x, aim_y) pixels."""
    return (round(aim_x - w / 2), round(aim_y - h * TRACKING_AIM_HEIGHT), w, h)


def wait(s: Steering, seconds: float, pose: tuple[float, float] = POSE) -> None:
    """Feed frames with nobody in them for this long."""
    for _ in range(round(seconds / DT)):
        s.update([], W, H, CENTER, pose, DT)


def test_turns_toward_the_target() -> None:
    # Lower X angle pans right, lower Y angle tilts up. Y was once negated like
    # X and drove the turret away from targets.
    step = Steering().update([box_at(W / 2 + 100, H / 2 + 100)], W, H, CENTER, POSE, DT)  # right and below
    assert step.state == LOCKED
    assert step.angles[0] < POSE[0] and step.angles[1] > POSE[1]

    step = Steering().update([box_at(W / 2 - 100, H / 2 - 100)], W, H, CENTER, POSE, DT)  # left and above
    assert step.angles[0] > POSE[0] and step.angles[1] < POSE[1]


def test_eases_toward_where_the_target_is() -> None:
    # 96 px right of center is 9 degrees at 640 px across a 60 degree lens
    off_px = W * 9 / CAMERA_HFOV_DEG
    s = Steering()
    first = s.update([box_at(W / 2 + off_px, H / 2)], W, H, CENTER, POSE, DT).angles[0]
    assert X_MID - 9 < first < X_MID            # part of the way on the first frame
    # The turret hasn't moved yet (same pose, same picture): the command keeps closing in
    second = s.update([box_at(W / 2 + off_px, H / 2)], W, H, CENTER, POSE, DT).angles[0]
    assert X_MID - 9 < second < first
    for _ in range(round(10 * TRACKING_SMOOTHING / DT)):
        last = s.update([box_at(W / 2 + off_px, H / 2)], W, H, CENTER, POSE, DT).angles[0]
    assert last == pytest.approx(X_MID - 9, abs=0.05)   # and ends on the target, not past it


def test_same_turn_at_any_resolution_and_frame_rate() -> None:
    def command(width: int, dt: float, seconds: float = 0.4) -> float:
        s, height = Steering(), width * 3 // 4
        scale = width / W
        box = box_at(width / 2 + 96 * scale, height / 2, w=round(100 * scale), h=round(200 * scale))
        for _ in range(round(seconds / dt)):
            angle = s.update([box], width, height, CENTER, POSE, dt).angles[0]
        return angle

    assert command(320, 0.1) == pytest.approx(command(640, 0.1), abs=0.1)   # was 2x apart: gain was per pixel
    assert command(640, 0.05) == pytest.approx(command(640, 0.1), abs=0.01)


def test_steers_from_the_pose_the_frame_was_taken_at() -> None:
    # Same picture, but the turret had already turned 5 degrees toward the
    # person when it was taken: the target is 5 degrees further round
    box = box_at(W / 2 + 96, H / 2)
    a, b = Steering(), Steering()
    for _ in range(30):
        still = a.update([box], W, H, CENTER, POSE, DT).angles[0]
        turned = b.update([box], W, H, CENTER, (X_MID - 5, Y_MID), DT).angles[0]
    assert turned == pytest.approx(still - 5, abs=0.05)


def test_holds_still_inside_the_dead_zone() -> None:
    off = TRACKING_DEAD_ZONE / 2
    step = Steering().update([box_at(W / 2 + off, H / 2 + off)], W, H, CENTER, POSE, DT)
    assert step.state == LOCKED and step.err == (0, 0) and step.angles is None


def test_dead_zone_shrinks_for_small_targets() -> None:
    # The same offset that a near (large) person's dead zone swallows must still
    # move the turret for a far (small) one, or it settles off them entirely
    off = TRACKING_DEAD_ZONE / 2
    step = Steering().update([box_at(W / 2 + off, H / 2 + off, w=40, h=40)], W, H, CENTER, POSE, DT)
    assert step.angles is not None
    assert step.angles[0] < POSE[0] and step.angles[1] > POSE[1]


def test_an_axis_inside_its_dead_zone_keeps_its_command() -> None:
    step = Steering().update([box_at(W / 2 + 100, H / 2 + 2)], W, H, CENTER, POSE, DT)
    assert step.angles[0] < POSE[0] and step.angles[1] == POSE[1]


def test_aims_the_boresight_not_the_frame_center() -> None:
    bore = (0.6, 0.4)
    on_bore = box_at(W * bore[0], H * bore[1])
    assert Steering().update([on_bore], W, H, bore, POSE, DT).angles is None
    assert Steering().update([on_bore], W, H, CENTER, POSE, DT).angles is not None


def test_takes_the_largest_person_first() -> None:
    small, big = box_at(200, 240, w=60, h=120), box_at(450, 240, w=160, h=320)
    assert Steering().update([small, big], W, H, CENTER, POSE, DT).target == big


def test_stays_on_the_same_person() -> None:
    small, big = box_at(200, 240, w=60, h=120), box_at(450, 240, w=160, h=320)
    s = Steering()
    s.update([small], W, H, CENTER, POSE, DT)
    # A bigger person walks in, and the detector lists them first
    assert s.update([big, small], W, H, CENTER, POSE, DT).target == small
    # A short dropout doesn't lose the lock...
    wait(s, STICKY_FOR - 2 * DT)
    assert s.update([big, small], W, H, CENTER, POSE, DT).target == small
    # ...but a longer one does, and it goes back to the largest
    wait(s, STICKY_FOR + DT)
    assert s.update([big, small], W, H, CENTER, POSE, DT).target == big


def test_a_new_target_is_steered_from_where_the_turret_is() -> None:
    s = Steering()
    for _ in range(20):
        s.update([box_at(W / 2 + 200, H / 2)], W, H, CENTER, POSE, DT)   # command now well to the right
    wait(s, STICKY_FOR + DT)
    step = s.update([box_at(W / 2 - 100, H / 2)], W, H, CENTER, POSE, DT)   # someone else, on the left
    assert step.angles[0] > POSE[0]   # eased from the pose, not from the old command


def test_holds_then_scans_when_nobody_is_there() -> None:
    s = Steering()
    for _ in range(round(SCAN_AFTER / DT) - 1):
        step = s.update([], W, H, CENTER, POSE, DT)
        assert step.state == SEARCHING and step.angles is None
    step = s.update([], W, H, CENTER, POSE, DT)
    assert step.state == SCANNING and step.target is None and step.err is None
    # X sweeps at SCAN_SPEED; Y eases toward the scan height at SCAN_Y_SPEED
    y_dir = 1 if SCAN_Y_ANGLE > Y_MID else -1
    assert step.angles == pytest.approx((X_MID + SCAN_SPEED * DT, Y_MID + y_dir * SCAN_Y_SPEED * DT))


def test_scan_speed_does_not_depend_on_servo_lag_or_frame_rate() -> None:
    def sweep(dt: float) -> float:
        s = Steering()
        for _ in range(round(SCAN_AFTER / dt)):
            s.update([], W, H, CENTER, POSE, dt)
        for _ in range(round(2.0 / dt)):
            # The pose never catches up (a lagging servo): the sweep carries on regardless
            step = s.update([], W, H, CENTER, POSE, dt)
        return step.angles[0]

    assert sweep(0.1) == pytest.approx(X_MID + SCAN_SPEED * 2.1, abs=0.01)
    assert sweep(0.05) == pytest.approx(sweep(0.1), abs=SCAN_SPEED * 0.1)


def test_a_camera_stall_is_not_followed_by_a_lunge() -> None:
    s = Steering()
    wait(s, SCAN_AFTER)
    before = s.update([], W, H, CENTER, POSE, DT).angles[0]
    after = s.update([], W, H, CENTER, POSE, 5.0).angles[0]   # 5 s without a frame
    assert after - before == pytest.approx(SCAN_SPEED * MAX_SCAN_GAP)


def test_a_detection_ends_the_scan() -> None:
    s = Steering()
    wait(s, SCAN_AFTER)
    assert s.update([box_at(W / 2, H / 2)], W, H, CENTER, POSE, DT).state == LOCKED
    assert s.update([], W, H, CENTER, POSE, DT).state == SEARCHING  # the clock started over


def test_scan_reverses_at_the_servo_limits() -> None:
    s = Steering()
    start = (SERVO_X_MAX_ANGLE - SCAN_SPEED * DT * 1.5, float(SCAN_Y_ANGLE))
    wait(s, SCAN_AFTER - DT, pose=start)
    xs = [s.update([], W, H, CENTER, start, DT).angles[0] for _ in range(4)]
    assert xs == pytest.approx([SERVO_X_MAX_ANGLE - SCAN_SPEED * DT * 0.5, SERVO_X_MAX_ANGLE,
                                SERVO_X_MAX_ANGLE - SCAN_SPEED * DT, SERVO_X_MAX_ANGLE - SCAN_SPEED * DT * 2])
    full_sweep = (SERVO_X_MAX_ANGLE - SERVO_X_MIN_ANGLE) / SCAN_SPEED
    lowest = min(s.update([], W, H, CENTER, start, DT).angles[0] for _ in range(round(full_sweep / DT) + 10))
    assert lowest == SERVO_X_MIN_ANGLE   # reaches the other limit and turns back, never past it


def test_closed_loop_settles_on_a_person() -> None:
    """A person fixed in the room, a camera that turns with the servos (the model
    in camera/virtual.py) and servos that reach each command before the next
    frame. A wrong sign on either axis makes the error grow instead of shrink."""
    px_per_deg = W / CAMERA_HFOV_DEG
    person_right, person_up = 15.0, 8.0  # degrees from straight ahead
    pose = POSE
    s = Steering()
    errors = []
    for _ in range(60):
        view_right, view_up = X_MID - pose[0], Y_MID - pose[1]
        aim_x = W / 2 + (person_right - view_right) * px_per_deg
        aim_y = H / 2 - (person_up - view_up) * px_per_deg
        errors.append(max(abs(aim_x - W / 2), abs(aim_y - H / 2)))
        step = s.update([box_at(aim_x, aim_y)], W, H, CENTER, pose, DT)
        assert step.state == LOCKED
        if step.angles is None:
            break
        pose = step.angles
    assert step.angles is None, "never settled"
    assert errors[-1] <= TRACKING_DEAD_ZONE
    # Box corners are whole pixels, hence the 1 px of slack
    assert all(b <= a + 1 for a, b in zip(errors, errors[1:])), errors
