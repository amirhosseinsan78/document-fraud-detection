"""Bounded local decoding with original-byte provenance and EXIF orientation."""

import hashlib
import io
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 24_000_000
MAX_DIMENSION = 12_000


@dataclass(frozen=True)
class ImageAsset:
    filename: str
    sha256: str
    bgr: np.ndarray

    @property
    def width(self) -> int:
        return self.bgr.shape[1]

    @property
    def height(self) -> int:
        return self.bgr.shape[0]


@contextmanager
def open_supported_image(data: bytes) -> Iterator[Image.Image]:
    """Open a bounded, single-image JPEG or PNG with consistent error messages."""
    if len(data) > MAX_BYTES:
        raise ValueError("Image exceeds the 25 MiB file limit.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as source:
                if source.format not in {"JPEG", "PNG"}:
                    raise ValueError(
                        f"File contents must be JPEG or PNG. Detected format: {source.format}."
                    )
                width, height = source.size
                if (
                    min(width, height) < 32
                    or max(width, height) > MAX_DIMENSION
                    or width * height > MAX_PIXELS
                ):
                    raise ValueError(
                        f"Image dimensions are {width} × {height} px. "
                        "Image must be 32+ pixels per side, ≤24 MP and ≤12000 per side."
                    )
                if getattr(source, "n_frames", 1) != 1:
                    raise ValueError("Animated and multi-frame images are not supported.")
                yield source
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("Image dimensions are too large to decode safely.") from exc
    except UnidentifiedImageError as exc:
        raise ValueError("Image is corrupt or its format could not be recognized.") from exc
    except (OSError, SyntaxError) as exc:
        raise ValueError("Image is corrupt or incomplete. The decoder could not read it.") from exc


def verify_image_container(data: bytes) -> None:
    with open_supported_image(data) as image:
        image.verify()


def decode_image(data: bytes, filename: str) -> ImageAsset:
    if Path(filename).suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("Choose a JPG or PNG image.")
    with open_supported_image(data) as source:
        # Mutates only the decoded in-memory image, never source file bytes.
        # Avoid the default extra full-size EXIF copy for unrotated images.
        ImageOps.exif_transpose(source, in_place=True)
        if "A" in source.getbands() or "transparency" in source.info:
            # Preserve white compositing without an RGBA background plus
            # a second full-size RGBA alpha_composite output.
            rgba = source if source.mode == "RGBA" else source.convert("RGBA")
            rgb_image = Image.new("RGB", source.size, "white")
            alpha = rgba.getchannel("A")
            rgb_image.paste(rgba, mask=alpha)
            alpha.close()
            if rgba is not source:
                rgba.close()
        else:
            rgb_image = source if source.mode == "RGB" else source.convert("RGB")
        try:
            bgr = cv2.cvtColor(np.asarray(rgb_image), cv2.COLOR_RGB2BGR)
        finally:
            if rgb_image is not source:
                rgb_image.close()
    bgr.setflags(write=False)
    return ImageAsset(Path(filename).name, hashlib.sha256(data).hexdigest(), bgr)


def read_image_bytes(path: Path) -> bytes:
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Image exceeds the 25 MiB file limit.")
    with path.open("rb") as stream:
        return stream.read(MAX_BYTES + 1)


def load_image(path: Path) -> ImageAsset:
    return decode_image(read_image_bytes(path), path.name)
