import time
from typing import Iterator

import pytest

import turret.controller as controller_mod
from turret.controller import TurretController


@pytest.fixture
def turret(monkeypatch: pytest.MonkeyPatch) -> Iterator[TurretController]:
    monkeypatch.setattr(controller_mod, 'DEV_MODE', True)  # no ServoKit: the servos are stubs
    t = TurretController()
    yield t
    t.release()


def test_angles_at_replays_a_move(turret: TurretController) -> None:
    home = turret.get_angles()
    time.sleep(0.1)
    t0 = time.monotonic()
    turret.set_angles(home[0] - 30, home[1])
    time.sleep(0.8)  # 30 degrees takes about 0.6 s
    end = time.monotonic()

    assert turret.angles_at(t0 - 0.05) == home  # before the move was commanded
    xs = [turret.angles_at(t0 + i * 0.05)[0] for i in range(1, 15)]
    assert all(b <= a for a, b in zip(xs, xs[1:]))  # in the order it happened
    assert home[0] > xs[3] > home[0] - 30           # 0.2 s in: on its way
    # The tracker steers from this, so it has to agree with where the servos are
    assert turret.angles_at(end) == turret.get_angles() == pytest.approx((home[0] - 30, home[1]))


def test_a_time_before_the_history_gives_the_oldest_pose(turret: TurretController) -> None:
    assert turret.angles_at(time.monotonic() - 60) == turret.get_angles()
