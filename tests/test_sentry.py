from config import SENTRY_HOLD, SENTRY_COOLDOWN
from tracking.sentry import Sentry, on_target, IDLE, ACQUIRING, COOLDOWN

CENTER = (0.5, 0.5)
ON = {'state': 'locked', 'target': [0.4, 0.2, 0.2, 0.6]}       # box spans the center
OFF = {'state': 'locked', 'target': [0.05, 0.2, 0.15, 0.6]}    # box off to the left
LOST = {'state': 'searching', 'target': None}


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_on_target_uses_margin() -> None:
    assert on_target([0.4, 0.2, 0.2, 0.6], CENTER)
    # Center sits in the box's outer edge (inside the trimmed margin): not on target
    assert not on_target([0.49, 0.2, 0.2, 0.6], CENTER)
    assert not on_target(None, CENTER)


def test_fires_only_after_hold() -> None:
    clock = Clock()
    s = Sentry(clock=clock)
    assert s.update(ON, CENTER) is False and s.state == ACQUIRING
    clock.t += SENTRY_HOLD * 0.5
    assert s.update(ON, CENTER) is False
    clock.t += SENTRY_HOLD * 0.6
    assert s.update(ON, CENTER) is True and s.state == COOLDOWN


def test_losing_target_restarts_hold() -> None:
    clock = Clock()
    s = Sentry(clock=clock)
    s.update(ON, CENTER)
    clock.t += SENTRY_HOLD * 0.9
    assert s.update(LOST, CENTER) is False and s.state == IDLE
    clock.t += SENTRY_HOLD * 0.2
    assert s.update(ON, CENTER) is False and s.state == ACQUIRING


def test_off_target_never_fires() -> None:
    clock = Clock()
    s = Sentry(clock=clock)
    for _ in range(20):
        clock.t += 0.1
        assert s.update(OFF, CENTER) is False


def test_cooldown_between_shots() -> None:
    clock = Clock()
    s = Sentry(clock=clock)
    s.update(ON, CENTER)
    clock.t += SENTRY_HOLD * 1.01
    assert s.update(ON, CENTER) is True
    clock.t += SENTRY_COOLDOWN * 0.9
    assert s.update(ON, CENTER) is False and s.state == COOLDOWN
    clock.t += SENTRY_COOLDOWN * 0.2
    assert s.update(ON, CENTER) is False and s.state == ACQUIRING  # must re-hold
    clock.t += SENTRY_HOLD * 1.01
    assert s.update(ON, CENTER) is True


def test_follows_boresight_not_center() -> None:
    clock = Clock()
    s = Sentry(clock=clock)
    bore = (0.12, 0.5)  # calibrated left: now OFF's box is the one under it
    s.update(OFF, bore)
    clock.t += SENTRY_HOLD * 1.01
    assert s.update(OFF, bore) is True


def test_stall_restarts_the_hold() -> None:
    from config import SENTRY_MAX_GAP
    clock = Clock()
    s = Sentry(clock=clock)
    s.update(ON, CENTER)
    clock.t += SENTRY_MAX_GAP + SENTRY_HOLD   # camera froze, then one frame arrives
    assert s.update(ON, CENTER) is False and s.state == ACQUIRING
    clock.t += SENTRY_HOLD * 1.01
    assert s.update(ON, CENTER) is True       # fires only after a live hold
