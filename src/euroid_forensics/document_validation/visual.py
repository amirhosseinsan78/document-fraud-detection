"""Uncalibrated geometry observations on the original decoded photo."""

from datetime import datetime, timezone

import cv2
import numpy as np

from euroid_forensics.image_processing.quality import assess_quality

VISUAL_VERSION = 1


def validate_boundary(points, width, height):
    """Reject invalid, out-of-frame or nonconvex stored overlay coordinates."""
    if not isinstance(points, (list, tuple)) or len(points) != 4:
        return ()
    if not all(
        isinstance(p, (list, tuple))
        and len(p) == 2
        and all(type(v) is int for v in p)
        and 0 <= p[0] < width
        and 0 <= p[1] < height
        for p in points
    ):
        return ()
    polygon = np.asarray(points, dtype=np.int32)
    if not cv2.isContourConvex(polygon) or cv2.contourArea(polygon) <= 0:
        return ()
    return tuple(tuple(p) for p in points)


def inspect_geometry(asset):
    """Reuse acquisition boundary detection, without altering source bytes."""
    _, points, _ = assess_quality(asset)
    points = validate_boundary(points, asset.width, asset.height)
    return {
        "version": VISUAL_VERSION,
        "source_sha256": asset.sha256,
        "width": asset.width,
        "height": asset.height,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "boundary": [list(p) for p in points],
    }


def describe_geometry(report, source_sha256, width=None, height=None):
    """Return safe display status, observation and validated overlay."""
    if (
        not isinstance(report, dict)
        or not source_sha256
        or report.get("source_sha256") != source_sha256
        or report.get("version") != VISUAL_VERSION
        or type(report.get("width")) is not int
        or type(report.get("height")) is not int
        or not 32 <= report["width"] <= 12000
        or not 32 <= report["height"] <= 12000
        or report["width"] * report["height"] > 24_000_000
        or (width is not None and report["width"] != width)
        or (height is not None and report["height"] != height)
    ):
        return "Not available", "Run visual geometry checks on the verified photo.", ()
    points = report.get("boundary")
    if points == []:
        return (
            "No candidate",
            "No card-like outline located. Check that all four corners are in frame "
            "and that the card stands out from the background.",
            (),
        )
    validated = validate_boundary(points, report["width"], report["height"])
    if not validated:
        return "Not available", "Saved boundary is invalid; rerun visual checks.", ()
    return (
        "Candidate only",
        "A possible card-like outline is available for manual inspection.",
        validated,
    )
