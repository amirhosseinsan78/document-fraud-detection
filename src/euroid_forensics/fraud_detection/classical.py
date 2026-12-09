"""Bounded, exploratory classical image measurements; never an authenticity verdict."""

import hashlib
from datetime import datetime, timezone
from io import BytesIO

import cv2
import numpy as np
from PIL import Image

from euroid_forensics.document_validation.visual import validate_boundary
from euroid_forensics.image_processing.quality import assess_quality
from euroid_forensics.services import check_cancelled

VERSION = 3
TOOLS = (
    "JPEG compression",
    "Double JPEG screening",
    "Error level analysis",
    "Noise inconsistency",
    "Copy-move screening",
    "Resampling screening",
)
LIMITS = (
    "Current encoding only; normal exports also produce compression artifacts.",
    "Approximate decoded DCT histogram diagnostic; not a validated double-compression detector.",
    "Recompression residuals depend on texture and encoding; bright regions do not establish editing.",
    "High-pass residual also contains edges and texture; not a camera fingerprint.",
    "Repeated print and security patterns can produce matches; translation-only screening.",
    "Periodic detail may come from print, JPEG blocks or acquisition; not a validated resampling detector.",
)


def row(name, observation, status="Descriptive only"):
    return {
        "tool": name,
        "status": status,
        "observation": observation,
        "limitation": LIMITS[TOOLS.index(name)],
    }


def _bounded(gray, edge=1000):
    scale = min(1.0, edge / max(gray.shape))
    return (
        cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        if scale < 1
        else gray
    )


def _jpeg(data, gray):
    with Image.open(BytesIO(data)) as image:
        if image.format != "JPEG":
            return [
                row(name, "Original container is not JPEG.", "Not applicable") for name in TOOLS[:2]
            ]
        tables = image.quantization or {}
        orientation = image.getexif().get(274, 1)
    quant = tables.get(0)
    if not quant or len(quant) != 64:
        return [
            row(name, "Usable luminance quantization table unavailable.", "Not available")
            for name in TOOLS[:2]
        ]
    first = row(
        TOOLS[0], f"{len(tables)} quantization tables; luminance steps {min(quant)}–{max(quant)}."
    )
    if orientation != 1:
        return [
            first,
            row(
                TOOLS[1],
                "EXIF-oriented display pixels do not preserve the native JPEG grid.",
                "Not available",
            ),
        ]
    # Native aligned blocks; do not resize before this measurement. Bound sample count.
    h, w = gray.shape
    block_rows, block_cols = h // 8, w // 8
    total = block_rows * block_cols
    indices = np.linspace(0, total - 1, min(total, 4096), dtype=np.int64)
    offsets = np.arange(8)
    yy = (indices // block_cols)[:, None, None] * 8 + offsets[None, :, None]
    xx = (indices % block_cols)[:, None, None] * 8 + offsets[None, None, :]
    sample = gray[yy, xx].astype(np.float32) - 128
    dct = np.array([cv2.dct(block) for block in sample])
    gaps = []
    for y, x in ((0, 1), (1, 0), (1, 1), (0, 2), (2, 0)):
        values = np.rint(dct[:, y, x] / quant[y * 8 + x]).astype(int)
        values = values[(values != 0) & (abs(values) <= 32)]
        if len(values) < 100:
            continue
        hist = np.bincount(values + 32, minlength=65)
        for side in (hist[1:32], hist[33:64]):
            occupied = np.flatnonzero(side)
            if len(occupied) >= 5:
                span = side[occupied[0] : occupied[-1] + 1]
                gaps.append(float(np.mean(span == 0)))
    second = row(
        TOOLS[1],
        f"Interior empty-bin fraction: {np.median(gaps):.3f} across {len(gaps)} histogram sides."
        if gaps
        else "Insufficient populated AC bins.",
        "Descriptive only" if gaps else "Not available",
    )
    return [first, second]


def _grid(values, rect, unit):
    # Persist only bounded, coarse diagnostic summaries, never source pixels.
    h, w = values.shape
    reduced = cv2.resize(
        values.astype(np.float32), (min(32, w), min(32, h)), interpolation=cv2.INTER_AREA
    )
    return {
        "rect": list(rect),
        "unit": unit,
        "values": np.round(reduced.astype(np.float64), 3).tolist(),
    }


def _ela(bgr, is_jpeg):
    if bgr.shape[0] * bgr.shape[1] > 8_000_000:
        return row(
            TOOLS[2], "Native recompression exceeds diagnostic pixel budget.", "Not available"
        )
    ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        return row(TOOLS[2], "Diagnostic encoding unavailable.", "Not available")
    decoded = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if decoded is None or decoded.shape != bgr.shape:
        return row(TOOLS[2], "Diagnostic decoding unavailable.", "Not available")
    residual = cv2.absdiff(bgr, decoded).mean(axis=2, dtype=np.float32)
    result = row(
        TOOLS[2],
        f"Mean absolute residual {residual.mean():.2f}; 95th percentile {np.percentile(residual, 95):.2f}. Fixed diagnostic encoding."
        + (
            ""
            if is_jpeg
            else " Non-JPEG input: recompression sensitivity only, not evidence of JPEG history."
        ),
    )
    result["grid"] = _grid(
        residual, (0, 0, bgr.shape[1], bgr.shape[0]), "Mean absolute pixel difference"
    )
    return result


def _noise(gray, rect):
    residual = gray.astype(np.float32) - cv2.GaussianBlur(gray.astype(np.float32), (5, 5), 0)
    h, w = gray.shape
    tiles = [
        residual[y : y + 32, x : x + 32] for y in range(0, h - 31, 32) for x in range(0, w - 31, 32)
    ]
    if not tiles:
        return row(TOOLS[3], "Insufficient image area.", "Not available")
    scales = np.array([np.median(abs(t - np.median(t))) for t in tiles])
    result = row(
        TOOLS[3],
        f"{len(scales)} tiles; median residual MAD {np.median(scales):.2f}; 10th-90th percentile {np.percentile(scales, 10):.2f}-{np.percentile(scales, 90):.2f}.",
    )
    x, y, _, _ = rect
    result["grid"] = _grid(
        scales.reshape(h // 32, w // 32),
        (x, y, w // 32 * 32, h // 32 * 32),
        "High-pass residual MAD",
    )
    return result


def _copy_move(gray, width, height):
    points, descriptors = cv2.SIFT_create(nfeatures=700).detectAndCompute(gray, None)
    if descriptors is None or len(points) < 8:
        return row(TOOLS[4], "Insufficient local features.", "Not available")
    matches = cv2.BFMatcher(cv2.NORM_L2).knnMatch(descriptors, descriptors, k=3)
    vectors = []
    pairs = []
    for group in matches:
        if len(group) != 3:
            continue
        _, a, b = group
        if a.distance >= 0.72 * b.distance or a.queryIdx >= a.trainIdx:
            continue
        dx, dy = np.subtract(points[a.trainIdx].pt, points[a.queryIdx].pt)
        if np.hypot(dx, dy) < 24:
            continue
        if dx < 0 or (dx == 0 and dy < 0):
            dx, dy = -dx, -dy
        vectors.append((round(dx / 8), round(dy / 8)))
        a_pt, b_pt = points[a.queryIdx].pt, points[a.trainIdx].pt
        pairs.append(
            [
                min(width - 1, max(0, round(a_pt[0] * width / gray.shape[1]))),
                min(height - 1, max(0, round(a_pt[1] * height / gray.shape[0]))),
                min(width - 1, max(0, round(b_pt[0] * width / gray.shape[1]))),
                min(height - 1, max(0, round(b_pt[1] * height / gray.shape[0]))),
            ]
        )
    counts = {}
    for vector in vectors:
        counts[vector] = counts.get(vector, 0) + 1
    result = row(
        TOOLS[4],
        f"{len(points)} features; {len(vectors)} nonlocal matches; largest translation cluster {max(counts.values(), default=0)}.",
    )
    result["pairs"] = pairs[:200]
    return result


def _resampling(gray, rect):
    f = gray.astype(np.float32)
    peaks = []
    spectra = []
    for axis in (0, 1):
        residual = np.abs(np.diff(f, n=2, axis=axis))
        profile = residual.mean(axis=1 - axis)
        if len(profile) < 32:
            continue
        power = np.abs(np.fft.rfft((profile - profile.mean()) * np.hanning(len(profile))))[2:]
        if power.size and power.mean() > 1e-8:
            peaks.append(float(power.max() / power.mean()))
            # Store a bounded averaged spectrum, not an inferred manipulation map.
            normalized = power / power.mean()
            blocks = np.array_split(normalized, min(64, len(normalized)))
            spectra.append(
                {
                    "axis": "Vertical" if axis == 0 else "Horizontal",
                    "values": [round(float(block.mean()), 3) for block in blocks],
                }
            )
    result = row(
        TOOLS[5],
        f"Directional residual spectral peak/mean: {', '.join(f'{p:.2f}' for p in peaks)}."
        if peaks
        else "Insufficient periodic detail.",
        "Descriptive only" if peaks else "Not available",
    )
    if spectra:
        result["spectra"] = spectra
        result["rect"] = list(rect)
    return result


def inspect_classical(data, asset, cancel):
    if hashlib.sha256(data).hexdigest() != asset.sha256:
        raise ValueError("Image analysis source mismatch.")
    gray = cv2.cvtColor(asset.bgr, cv2.COLOR_BGR2GRAY)
    small = _bounded(gray)
    # Avoid introducing interpolation into residual-based measurements.
    h, w = gray.shape
    x, y = max(0, (w - 1000) // 2), max(0, (h - 1000) // 2)
    native = gray[y : y + 1000, x : x + 1000]
    rect = (x, y, native.shape[1], native.shape[0])
    check_cancelled(cancel)
    rows = _jpeg(data, gray)
    check_cancelled(cancel)
    rows.append(_ela(asset.bgr, rows[0]["status"] != "Not applicable"))
    for measure, sample in ((_noise, native), (_copy_move, small), (_resampling, native)):
        check_cancelled(cancel)
        result = measure(sample, w, h) if measure is _copy_move else measure(sample, rect)
        if sample.shape != gray.shape:
            result["observation"] += (
                " Bounded native center sample."
                if sample is native
                else " Bounded display-scale analysis."
            )
        rows.append(result)
    return {
        "version": VERSION,
        "source_sha256": asset.sha256,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "width": w,
        "height": h,
        "results": rows,
    }


def validated_rows(report, source_sha256):
    if (
        not isinstance(report, dict)
        or not source_sha256
        or report.get("source_sha256") != source_sha256
        or report.get("version") != VERSION
    ):
        return []
    results = report.get("results")
    if not isinstance(results, list) or len(results) != len(TOOLS):
        return []
    for name, result, limit in zip(TOOLS, results, LIMITS, strict=True):
        if (
            not isinstance(result, dict)
            or result.get("tool") != name
            or result.get("limitation") != limit
            or result.get("status") not in {"Descriptive only", "Not applicable", "Not available"}
            or not isinstance(result.get("observation"), str)
        ):
            return []
    return results


def diagnostic_grid(report, source_sha256, index, width, height):
    rows = validated_rows(report, source_sha256)
    if (
        not rows
        or index not in (2, 3)
        or report.get("width") != width
        or report.get("height") != height
    ):
        return None
    grid = rows[index].get("grid")
    if not isinstance(grid, dict):
        return None
    if grid.get("unit") != (
        "Mean absolute pixel difference" if index == 2 else "High-pass residual MAD"
    ):
        return None
    rect = grid.get("rect")
    if not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect):
        return None
    x, y, w, h = rect
    if min(x, y) < 0 or min(w, h) < 1 or x + w > width or y + h > height:
        return None
    values = grid.get("values")
    if (
        not isinstance(values, list)
        or not 1 <= len(values) <= 32
        or not all(isinstance(r, list) and 1 <= len(r) <= 32 for r in values)
    ):
        return None
    if any(len(r) != len(values[0]) for r in values) or any(
        type(v) not in (float, int) or not 0 <= v <= 255 for r in values for v in r
    ):
        return None
    return rect, np.asarray(values, dtype=np.float32)


def diagnostic_details(report, source_sha256, index, width, height):
    rows = validated_rows(report, source_sha256)
    if not rows or report.get("width") != width or report.get("height") != height:
        return None
    if index == 4:
        pairs = rows[index].get("pairs")
        if not isinstance(pairs, list) or len(pairs) > 200:
            return None
        if any(
            not isinstance(p, list)
            or len(p) != 4
            or any(type(v) is not int for v in p)
            or not (
                0 <= p[0] < width
                and 0 <= p[2] < width
                and 0 <= p[1] < height
                and 0 <= p[3] < height
            )
            for p in pairs
        ):
            return None
        return {"pairs": pairs}
    if index == 5:
        spectra = rows[index].get("spectra")
        rect = rows[index].get("rect")
        if not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect):
            return None
        x, y, w, h = rect
        if min(x, y) < 0 or min(w, h) < 1 or x + w > width or y + h > height:
            return None
        if not isinstance(spectra, list) or not 1 <= len(spectra) <= 2:
            return None
        axes = set()
        for series in spectra:
            if (
                not isinstance(series, dict)
                or series.get("axis") not in ("Horizontal", "Vertical")
                or series["axis"] in axes
            ):
                return None
            axes.add(series["axis"])
            values = series.get("values")
            if (
                not isinstance(values, list)
                or not 1 <= len(values) <= 64
                or any(type(v) not in (int, float) or not 0 <= v <= 1000 for v in values)
            ):
                return None
        return {"spectra": spectra, "rect": rect}
    return None


def card_region_quality(asset):
    """Measure only an explicitly labelled candidate polygon, without rectification."""
    _, boundary, _ = assess_quality(asset)
    points = validate_boundary(boundary, asset.width, asset.height)
    if not points:
        return (
            "Card region quality",
            "Not assessed",
            "No usable candidate outline. Whole-photo results remain separate.",
        )
    polygon = np.asarray(points, np.int32)
    x, y, w, h = cv2.boundingRect(polygon)
    if w * h > 8_000_000:
        return (
            "Card region quality",
            "Not assessed",
            "Candidate region exceeds diagnostic pixel budget.",
        )
    gray = cv2.cvtColor(asset.bgr[y : y + h, x : x + w], cv2.COLOR_BGR2GRAY)
    mask = np.zeros(gray.shape, np.uint8)
    cv2.fillConvexPoly(mask, polygon - np.array([x, y], np.int32), 255)
    mask = cv2.erode(mask, np.ones((5, 5), np.uint8))
    selected = mask > 0
    if not selected.any():
        return ("Card region quality", "Not assessed", "Candidate area too small.")
    values = gray[selected]
    lap = cv2.Laplacian(gray, cv2.CV_64F)[selected]
    return (
        "Card region quality",
        "Descriptive only",
        f"Candidate polygon only: detail {lap.var():.1f}; brightness {values.mean():.1f}/255; contrast {values.std():.1f}/255. Outline is not verified.",
    )
