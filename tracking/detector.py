import os

import cv2

from config import (
    TRACKING_DOWNSCALE_WIDTH, TRACKING_DOWNSCALE_HEIGHT,
    DETECTOR, SSD_MODEL_DIR, SSD_CONFIDENCE,
)

MIN_WEIGHT = 0.3

SSD_PROTOTXT = os.path.join(SSD_MODEL_DIR, "MobileNetSSD_deploy.prototxt")
SSD_WEIGHTS = os.path.join(SSD_MODEL_DIR, "MobileNetSSD_deploy.caffemodel")
SSD_INPUT = 300
SSD_PERSON = 15  # PASCAL VOC class id


class HOGPersonDetector:
    def __init__(self):
        self._hog = cv2.HOGDescriptor()
        self._hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

    def detect(self, frame):
        """Run detection on a frame. Returns list of (x, y, w, h) bounding boxes."""
        small = cv2.resize(frame, (TRACKING_DOWNSCALE_WIDTH, TRACKING_DOWNSCALE_HEIGHT))
        boxes, weights = self._hog.detectMultiScale(
            small, winStride=(4, 4), padding=(8, 8), scale=1.05,
        )

        # Scale boxes back to original frame size
        scale_x = frame.shape[1] / TRACKING_DOWNSCALE_WIDTH
        scale_y = frame.shape[0] / TRACKING_DOWNSCALE_HEIGHT

        results = []
        for i, (x, y, w, h) in enumerate(boxes):
            if weights[i] < MIN_WEIGHT:
                continue
            results.append((
                int(x * scale_x), int(y * scale_y),
                int(w * scale_x), int(h * scale_y),
            ))
        return results


class SSDPersonDetector:
    """MobileNet-SSD (Caffe, PASCAL VOC) through OpenCV DNN.

    Measured 2026-11-30 at 640x480: 49 ms/frame on the Pi 5 vs 104 ms for HOG,
    and it found people HOG missed (partial bodies, close range) at 0.87-1.00
    confidence on OpenCV's sample photos.
    """

    def __init__(self):
        self._net = cv2.dnn.readNetFromCaffe(SSD_PROTOTXT, SSD_WEIGHTS)

    def detect(self, frame) -> list[tuple[int, int, int, int]]:
        h, w = frame.shape[:2]
        blob = cv2.dnn.blobFromImage(
            cv2.resize(frame, (SSD_INPUT, SSD_INPUT)), 0.007843, (SSD_INPUT, SSD_INPUT), 127.5,
        )
        self._net.setInput(blob)
        results = []
        # Each row: [batch, class, confidence, x1, y1, x2, y2], corners as 0..1
        for _, cls, conf, x1, y1, x2, y2 in self._net.forward()[0, 0]:
            if int(cls) != SSD_PERSON or conf < SSD_CONFIDENCE:
                continue
            x1, y1 = max(0.0, x1) * w, max(0.0, y1) * h
            x2, y2 = min(1.0, x2) * w, min(1.0, y2) * h
            if x2 > x1 and y2 > y1:
                results.append((int(x1), int(y1), int(x2 - x1), int(y2 - y1)))
        return results


def make_detector():
    """The configured detector, or HOG if the SSD model files aren't downloaded."""
    if DETECTOR == "ssd":
        if os.path.exists(SSD_PROTOTXT) and os.path.exists(SSD_WEIGHTS):
            print("[Detector] MobileNet-SSD")
            return SSDPersonDetector()
        print(f"[Detector] SSD model not found in {SSD_MODEL_DIR}; run scripts/get_model.sh. Using HOG")
    else:
        print("[Detector] HOG")
    return HOGPersonDetector()
