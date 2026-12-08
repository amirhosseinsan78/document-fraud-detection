"""Fixed-scale, read-only visualization of uncalibrated model observations."""

import cv2
import numpy as np

from euroid_forensics.image_processing.loading import ImageAsset


def render_map(asset: ImageAsset, values, mode: str, opacity: float = 0.5) -> ImageAsset:
    values = np.asarray(values, dtype=np.float32)
    if (
        values.shape != (asset.height, asset.width)
        or not np.isfinite(values).all()
        or values.min() < 0
        or values.max() > 1
    ):
        raise ValueError("Map is invalid or does not align with the source image.")
    if not 0 <= opacity <= 1:
        raise ValueError("Opacity must be between 0 and 1.")
    scaled = np.rint(values * 255).astype(np.uint8)
    if mode == "confidence":
        bgr = cv2.cvtColor(scaled, cv2.COLOR_GRAY2BGR)
    else:
        bgr = cv2.applyColorMap(scaled, cv2.COLORMAP_INFERNO)
        if mode == "overlay":
            bgr = cv2.addWeighted(asset.bgr, 1 - opacity, bgr, opacity, 0)
        elif mode != "localization":
            raise ValueError("Unknown map display mode.")
    bgr.setflags(write=False)
    return ImageAsset(asset.filename, asset.sha256, bgr)
