import json
import os
import threading

from config import BORESIGHT_FILE, BORESIGHT_MAX_OFFSET

CENTER = (0.5, 0.5)


class Boresight:
    """Where darts land in the camera view, as a 0..1 point.

    The barrel sits off the camera axis, so the frame center isn't where shots
    go. The reticle, click-to-aim, the tracker and the sentry all aim this
    point at the target instead. Saved to BORESIGHT_FILE so it survives restarts.
    """

    def __init__(self, path: str = BORESIGHT_FILE):
        self._path = path
        self._lock = threading.Lock()
        self._point = self._load()

    def _load(self) -> tuple[float, float]:
        try:
            with open(self._path) as f:
                x, y = json.load(f)['boresight']
            return self._clamp(float(x), float(y))
        except (OSError, ValueError, KeyError, TypeError):
            return CENTER

    @staticmethod
    def _clamp(x: float, y: float) -> tuple[float, float]:
        lo, hi = 0.5 - BORESIGHT_MAX_OFFSET, 0.5 + BORESIGHT_MAX_OFFSET
        return (round(min(hi, max(lo, x)), 4), round(min(hi, max(lo, y)), 4))

    def point(self) -> tuple[float, float]:
        with self._lock:
            return self._point

    def set(self, x: float, y: float) -> tuple[float, float]:
        with self._lock:
            self._point = self._clamp(x, y)
            tmp = self._path + '.tmp'
            with open(tmp, 'w') as f:
                json.dump({'boresight': list(self._point)}, f)
            os.replace(tmp, self._path)  # atomic: a crash mid-write can't corrupt it
            return self._point

    def reset(self) -> tuple[float, float]:
        return self.set(*CENTER)
