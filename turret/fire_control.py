import threading
import time
from typing import Callable

from config import ARM_TIMEOUT, MAGAZINE_SIZE

# Why a fire request was refused (sent to the client that asked)
SAFE = 'safe'            # not armed
EMPTY = 'empty'          # sentry won't fire on an empty magazine
CYCLING = 'cycling'      # trigger still resetting from the last shot


class FireControl:
    """Who may fire, and how many darts are left. One owner for arm state,
    the magazine, the shot count and the sentry switch.

    The server boots SAFE. Arming is a deliberate UI action; it lapses after
    ARM_TIMEOUT seconds without human input (sentry shots don't count), when
    the last client disconnects, and on every restart.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._armed = False
        self._sentry = False
        # Which client armed it and which switched sentry on (only meaningful
        # while that switch is on; each arm / set_sentry overwrites its own)
        self._armed_by: str | None = None
        self._sentry_by: str | None = None
        self._rounds = MAGAZINE_SIZE
        self._shots = 0
        self._last_human = clock()

    def touch(self) -> None:
        """Record human input; keeps an armed turret armed."""
        with self._lock:
            self._last_human = self._clock()

    def arm(self, on: bool, by: str | None = None) -> None:
        """by names the client arming it; see client_left()."""
        with self._lock:
            self._armed = on
            self._armed_by = by
            self._last_human = self._clock()
            if not on:
                self._sentry = False  # sentry can't outlive the arm switch

    def set_sentry(self, on: bool, by: str | None = None) -> bool:
        """Sentry needs the turret armed. Returns the resulting state."""
        with self._lock:
            self._sentry = on and self._armed
            self._sentry_by = by
            self._last_human = self._clock()
            return self._sentry

    def client_left(self, who: str) -> bool:
        """A client disconnected: what it switched on lapses with its link.

        Disarms if it armed the turret; turns sentry off if it switched sentry
        on. True if anything changed. Waiting for the last client to leave let
        a phone that dropped off WiFi leave the turret armed (sentry and all)
        for the whole ARM_TIMEOUT whenever a tab sat open on another machine.
        """
        with self._lock:
            if self._armed and self._armed_by == who:
                self._armed = False
                self._sentry = False
                return True
            if self._sentry and self._sentry_by == who:
                self._sentry = False
                return True
            return False

    def expire(self) -> bool:
        """Disarm if armed and idle past ARM_TIMEOUT. True if this call disarmed it."""
        with self._lock:
            return self._expire_locked()

    def _expire_locked(self) -> bool:
        if not self._armed or ARM_TIMEOUT <= 0:
            return False
        if self._clock() - self._last_human < ARM_TIMEOUT:
            return False
        self._armed = False
        self._sentry = False
        return True

    def check(self, sentry: bool = False) -> str | None:
        """None if a shot may be attempted, else the reason it may not.

        A manual shot on an empty magazine is allowed: the count can be wrong
        (a jam, a hand reload), and the person can see the barrel.
        """
        with self._lock:
            # Enforce the timeout here too, not only from the telemetry loop: the
            # interlock can't depend on another thread staying alive
            self._expire_locked()
            if not self._armed:
                return SAFE
            if sentry and (not self._sentry or self._rounds == 0):
                return EMPTY if self._rounds == 0 else SAFE
            return None

    def record_shot(self) -> None:
        with self._lock:
            self._shots += 1
            self._rounds = max(0, self._rounds - 1)

    def reload(self) -> None:
        with self._lock:
            self._rounds = MAGAZINE_SIZE
            self._last_human = self._clock()

    def snapshot(self) -> dict:
        with self._lock:
            remaining = None
            if self._armed and ARM_TIMEOUT > 0:
                remaining = max(0, round(ARM_TIMEOUT - (self._clock() - self._last_human)))
            return {
                'armed': self._armed,
                'sentry': self._sentry,
                'rounds': self._rounds,
                'magazine': MAGAZINE_SIZE,
                'shots': self._shots,
                'disarm_in': remaining,
            }
