import time
from typing import Callable

from config import SENTRY_HOLD, SENTRY_COOLDOWN, SENTRY_BOX_MARGIN, SENTRY_MAX_GAP

# Sentry states, reported to the HUD
IDLE = 'idle'            # no target under the boresight
ACQUIRING = 'acquiring'  # on target, waiting out SENTRY_HOLD
COOLDOWN = 'cooldown'    # just fired, waiting out SENTRY_COOLDOWN


def on_target(target: list[float] | None, boresight: tuple[float, float]) -> bool:
    """True if the boresight point is inside the target box minus a margin.

    A box test scales with distance by itself: a far person is a small box, so
    the turret has to be closer to dead on before it fires.
    """
    if not target:
        return False
    x, y, w, h = target
    bx, by = boresight
    mx, my = w * SENTRY_BOX_MARGIN, h * SENTRY_BOX_MARGIN
    return x + mx <= bx <= x + w - mx and y + my <= by <= y + h - my


class Sentry:
    """Decides when to auto-fire from the tracker's per-frame payload.

    Fires once the boresight has stayed on the target for SENTRY_HOLD, then
    waits SENTRY_COOLDOWN before it can start acquiring again. Whether firing
    is allowed at all (armed, rounds left) is FireControl's call, not this one's.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self.state = IDLE
        self._since = 0.0
        self._last_update = None

    def reset(self) -> None:
        self.state = IDLE
        self._last_update = None

    def update(self, payload: dict, boresight: tuple[float, float]) -> bool:
        """Feed one tracker frame. True means fire now."""
        now = self._clock()
        # A gap in frames means the camera or tracker stalled; the hold must be
        # seen over live frames, so start it over rather than fire on recovery
        stalled = self._last_update is not None and now - self._last_update > SENTRY_MAX_GAP
        self._last_update = now
        if stalled and self.state == ACQUIRING:
            self.state = IDLE
        if self.state == COOLDOWN:
            if now - self._since < SENTRY_COOLDOWN:
                return False
            self.state = IDLE

        if payload.get('state') != 'locked' or not on_target(payload.get('target'), boresight):
            self.state = IDLE
            return False

        if self.state == IDLE:
            self.state = ACQUIRING
            self._since = now
            return False

        if now - self._since >= SENTRY_HOLD:
            self.state = COOLDOWN
            self._since = now
            return True
        return False
