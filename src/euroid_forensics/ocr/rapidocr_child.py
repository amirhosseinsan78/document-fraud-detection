"""Isolated, offline RapidOCR adapter. PNG in, JSON text boxes out."""

import json
import sys

import cv2
import numpy as np
from rapidocr import RapidOCR


def detect(engine, image):
    result = engine(image)
    if result.boxes is None or result.txts is None or result.scores is None:
        return []
    return [
        {"box": box.tolist(), "text": value, "confidence": float(score) * 100}
        for box, value, score in zip(result.boxes, result.txts, result.scores)
    ]


def main():
    image = cv2.imdecode(np.frombuffer(sys.stdin.buffer.read(), np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Invalid OCR image")
    engine = RapidOCR()
    first = detect(engine, image)
    passes = [first]
    if len(first) >= 3:
        # A second detection pass on the text envelope recovers small print
        # when the photographed card occupies only part of the frame.
        points = np.concatenate([np.asarray(entry["box"]) for entry in first])
        low, high = points.min(axis=0), points.max(axis=0)
        span = high - low
        h, w = image.shape[:2]
        pad = span * 0.12
        x0, y0 = np.maximum(0, np.floor(low - pad)).astype(int)
        x1, y1 = np.minimum([w, h], np.ceil(high + pad)).astype(int)
        if min(x1 - x0, y1 - y0) >= 64 and (x1 - x0) * (y1 - y0) < 0.82 * w * h:
            cropped = detect(engine, image[y0:y1, x0:x1])
            for entry in cropped:
                entry["box"] = (np.asarray(entry["box"]) + [int(x0), int(y0)]).tolist()
            passes.append(cropped)
    sys.stdout.buffer.write(json.dumps(passes, ensure_ascii=False, allow_nan=False).encode("utf-8"))


if __name__ == "__main__":
    main()
