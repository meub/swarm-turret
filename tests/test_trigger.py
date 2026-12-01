import time

from config import TRIGGER_FIRE_ANGLE, TRIGGER_RESET_ANGLE
from turret.trigger import Trigger


class FlakyKit:
    """PCA9685 stand-in whose trigger-reset writes fail a set number of times."""

    def __init__(self, reset_failures: int) -> None:
        self.reset_failures = reset_failures
        self.writes: list[float | None] = []
        kit = self

        class Channel:
            @property
            def angle(self) -> None:
                return None

            @angle.setter
            def angle(self, value: float | None) -> None:
                if value == TRIGGER_RESET_ANGLE and kit.armed_to_fail and kit.reset_failures > 0:
                    kit.reset_failures -= 1
                    raise OSError('I2C remote I/O error')
                kit.writes.append(value)

        self.armed_to_fail = False
        self.servo = {13: Channel()}


def test_failed_reset_retries_and_blocks_fire_until_it_lands() -> None:
    kit = FlakyKit(reset_failures=3)
    trig = Trigger(kit, 13)            # boot reset succeeds
    kit.armed_to_fail = True
    assert trig.fire() is True
    time.sleep(0.4)                    # pull + hold done, reset failing and retrying
    assert trig.fire() is False        # refused while the trigger may still be pulled
    deadline = time.time() + 3
    while time.time() < deadline and not trig.fire():
        time.sleep(0.05)
    assert kit.writes[-2:] == [TRIGGER_RESET_ANGLE, TRIGGER_FIRE_ANGLE]  # reset landed, then next shot
    assert kit.reset_failures == 0
