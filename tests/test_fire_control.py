import pytest

from config import ARM_TIMEOUT, MAGAZINE_SIZE
from turret.fire_control import FireControl, SAFE, EMPTY


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def fc(clock: Clock) -> FireControl:
    return FireControl(clock=clock)


def test_boots_safe(fc: FireControl) -> None:
    assert fc.snapshot()['armed'] is False
    assert fc.check() == SAFE


def test_armed_allows_manual_fire(fc: FireControl) -> None:
    fc.arm(True)
    assert fc.check() is None


def test_record_shot_counts_down_and_floors_at_zero(fc: FireControl) -> None:
    fc.arm(True)
    for _ in range(MAGAZINE_SIZE + 3):
        fc.record_shot()
    snap = fc.snapshot()
    assert snap['rounds'] == 0
    assert snap['shots'] == MAGAZINE_SIZE + 3


def test_manual_fire_allowed_on_empty_but_sentry_is_not(fc: FireControl) -> None:
    fc.arm(True)
    assert fc.set_sentry(True)
    for _ in range(MAGAZINE_SIZE):
        fc.record_shot()
    assert fc.check() is None            # the count may be wrong; a person can see
    assert fc.check(sentry=True) == EMPTY


def test_reload_refills(fc: FireControl) -> None:
    fc.record_shot()
    fc.reload()
    assert fc.snapshot()['rounds'] == MAGAZINE_SIZE


def test_sentry_requires_armed(fc: FireControl) -> None:
    assert fc.set_sentry(True) is False
    fc.arm(True)
    assert fc.set_sentry(True) is True
    assert fc.check(sentry=True) is None


def test_sentry_shot_refused_when_sentry_off(fc: FireControl) -> None:
    fc.arm(True)
    assert fc.check(sentry=True) == SAFE


def test_disarm_clears_sentry(fc: FireControl) -> None:
    fc.arm(True)
    fc.set_sentry(True)
    fc.arm(False)
    snap = fc.snapshot()
    assert snap['sentry'] is False and snap['armed'] is False


def test_auto_disarm_after_idle(fc: FireControl, clock: Clock) -> None:
    fc.arm(True)
    fc.set_sentry(True)
    clock.t += ARM_TIMEOUT - 1
    assert fc.expire() is False
    clock.t += 2
    assert fc.expire() is True
    snap = fc.snapshot()
    assert snap['armed'] is False and snap['sentry'] is False
    assert fc.expire() is False          # reports the transition once


def test_human_input_keeps_it_armed(fc: FireControl, clock: Clock) -> None:
    fc.arm(True)
    clock.t += ARM_TIMEOUT - 10
    fc.touch()
    clock.t += ARM_TIMEOUT - 10
    assert fc.expire() is False


def test_sentry_shots_do_not_extend_arm(fc: FireControl, clock: Clock) -> None:
    fc.arm(True)
    fc.set_sentry(True)
    for _ in range(3):
        clock.t += ARM_TIMEOUT / 3
        fc.record_shot()                 # sentry firing is not human input
    clock.t += 1
    assert fc.expire() is True


def test_disarm_countdown(fc: FireControl, clock: Clock) -> None:
    assert fc.snapshot()['disarm_in'] is None
    fc.arm(True)
    clock.t += 60
    assert fc.snapshot()['disarm_in'] == ARM_TIMEOUT - 60


def test_check_enforces_timeout_without_the_telemetry_loop(fc: FireControl, clock: Clock) -> None:
    fc.arm(True)
    clock.t += ARM_TIMEOUT + 1
    assert fc.check() == SAFE            # no expire() call needed
    assert fc.snapshot()['armed'] is False


def test_arming_client_leaving_makes_it_safe(fc: FireControl) -> None:
    fc.arm(True, by='phone')
    fc.set_sentry(True, by='phone')
    assert fc.client_left('laptop') is False      # a bystander tab closing changes nothing
    assert fc.snapshot()['armed'] is True
    assert fc.client_left('phone') is True
    snap = fc.snapshot()
    assert snap['armed'] is False and snap['sentry'] is False
    assert fc.client_left('phone') is False       # reports the transition once


def test_sentry_lapses_with_the_client_that_switched_it_on(fc: FireControl) -> None:
    fc.arm(True, by='laptop')
    fc.set_sentry(True, by='phone')
    assert fc.client_left('phone') is True
    snap = fc.snapshot()
    assert snap['armed'] is True and snap['sentry'] is False


def test_a_past_armer_leaving_does_not_disarm_someone_elses_arm(fc: FireControl, clock: Clock) -> None:
    fc.arm(True, by='phone')
    clock.t += ARM_TIMEOUT + 1
    assert fc.expire() is True
    fc.arm(True, by='laptop')
    assert fc.client_left('phone') is False
    assert fc.snapshot()['armed'] is True
