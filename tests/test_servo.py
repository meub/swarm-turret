from config import SERVO_MOTION_HZ
from turret.servo import Servo

PIN = 12
DT = 1.0 / SERVO_MOTION_HZ


class FlakyKit:
    """PCA9685 stand-in whose writes fail while `down` is set."""

    def __init__(self) -> None:
        self.down = False
        self.writes: list[float] = []
        kit = self

        class Channel:
            @property
            def angle(self) -> None:
                return None

            @angle.setter
            def angle(self, value: float) -> None:
                if kit.down:
                    raise OSError('I2C remote I/O error')
                kit.writes.append(value)

        self.servo = {PIN: Channel()}


def step_through_outage(servo: Servo, ticks: int) -> None:
    for _ in range(ticks):
        try:
            servo.step(DT)
        except OSError:
            pass  # the motion loop logs these and keeps going


def test_a_failed_write_is_retried_until_it_lands() -> None:
    kit = FlakyKit()
    servo = Servo(kit, PIN, 0, 180)      # homes to 90
    servo.set_angle(100)
    kit.down = True
    step_through_outage(servo, 4 * SERVO_MOTION_HZ)  # long past the end of the move
    # The angle used to be recorded before the write, so a failed last write
    # looked settled and was never sent again
    assert servo.get_angle() == 90       # still where the servo really is
    kit.down = False
    servo.step(DT)
    assert kit.writes[-1] == 100 and servo.get_angle() == 100
    servo.step(DT)
    assert kit.writes.count(100) == 1    # settled: no more bus traffic
