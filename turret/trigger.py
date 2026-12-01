import time
import threading

from config import (
    TRIGGER_FIRE_ANGLE, TRIGGER_RESET_ANGLE,
    TRIGGER_FIRE_DURATION, TRIGGER_DEBOUNCE,
)


class Trigger:
    def __init__(self, kit, pin):
        self._kit = kit
        self._pin = pin
        # Held for the whole fire cycle. A time-based debounce shorter than the
        # hold let two cycles overlap, so the second press never re-pulled the
        # trigger (measured 2026-11-26: presses 0.25s apart gave one shot).
        self._busy = threading.Lock()
        self.reset()

    def reset(self) -> None:
        """Return the trigger to rest. Called at boot in case a crash left it pulled."""
        if self._kit is not None:
            self._kit.servo[self._pin].angle = TRIGGER_RESET_ANGLE

    def fire(self) -> bool:
        """Start a fire cycle. False if the previous shot is still cycling."""
        if not self._busy.acquire(blocking=False):
            return False

        t = threading.Thread(target=self._fire_sequence, daemon=True)
        t.start()
        return True

    def _fire_sequence(self):
        try:
            if self._kit is not None:
                self._kit.servo[self._pin].angle = TRIGGER_FIRE_ANGLE
                time.sleep(TRIGGER_FIRE_DURATION)
            else:
                print(f"[DEV] Fire on pin {self._pin}")
                time.sleep(TRIGGER_FIRE_DURATION)
        except Exception as e:
            print(f"[Trigger] Could not fire: {e}")
        finally:
            # Reset in finally: if this write failed inside the try, the except
            # swallowed it and left the trigger pulled
            self._reset_until_done()
            # Let the servo travel back before the next pull can start
            time.sleep(TRIGGER_DEBOUNCE)
            self._busy.release()

    def _reset_until_done(self) -> None:
        """Retry the reset until it lands, holding the cycle lock meanwhile.

        Giving up after a few tries left the trigger pulled (a full-auto blaster
        keeps feeding darts) with the lock free for the next shot. While this
        loops, every fire request is refused.
        """
        delay, failures = 0.05, 0
        while True:
            try:
                self.reset()
                if failures:
                    print(f"[Trigger] Reset succeeded after {failures} failure(s)")
                return
            except Exception as e:
                failures += 1
                if failures <= 3 or failures % 20 == 0:
                    print(f"[Trigger] Reset failed ({failures}x), retrying: {e}")
                time.sleep(delay)
                delay = min(1.0, delay * 2)

    def release(self) -> None:
        """Stop sending pulses so the servo goes limp. Used at shutdown.

        Waits for an in-flight shot so pulses are never cut with the trigger
        pulled, and keeps the lock so no new shot can start.
        """
        self._busy.acquire(timeout=TRIGGER_FIRE_DURATION + TRIGGER_DEBOUNCE + 1)
        if self._kit is not None:
            self._kit.servo[self._pin].angle = None
