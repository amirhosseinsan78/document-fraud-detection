"""Read the small set of image metadata fields shown during admin review."""

import re
from datetime import datetime
from struct import error as StructError

from PIL import Image
from PIL.ExifTags import IFD, Base

ORIENTATIONS = {
    1: "Normal",
    2: "Mirrored horizontally",
    3: "Rotate 180°",
    4: "Mirrored vertically",
    5: "Mirror across the top-left to bottom-right diagonal",
    6: "Rotate 90° clockwise",
    7: "Mirror across the top-right to bottom-left diagonal",
    8: "Rotate 90° counterclockwise",
}


def metadata_checks(image: Image.Image) -> list[tuple[str, str, str]]:
    """Report embedded values as observations. The caller has decoded the image."""
    has_exif = bool(image.info.get("exif") or image.info.get("Raw profile type exif"))
    exif = {}
    capture_tags = {}
    exif_detail = "Embedded EXIF is contextual information." if has_exif else "No embedded EXIF."
    try:
        exif = image.getexif()
        capture_tags = exif.get_ifd(IFD.Exif)
    except (OSError, SyntaxError, TypeError, ValueError, StructError):
        exif_detail = "Some EXIF fields could not be read."

    orientation = exif.get(Base.Orientation)
    if isinstance(orientation, int) and orientation in ORIENTATIONS:
        orientation_check = (
            "Image orientation",
            "Observed",
            f"{ORIENTATIONS[orientation]} (stored value {orientation}).",
        )
    else:
        detail = (
            "No orientation tag is available."
            if orientation is None
            else "The stored orientation value is unrecognized."
        )
        orientation_check = ("Image orientation", "Not available", detail)

    # Prefer the standard EXIF subdirectory. Some writers put these tags in the main IFD.
    capture = _capture_time(
        capture_tags.get(Base.DateTimeOriginal, exif.get(Base.DateTimeOriginal)),
        capture_tags.get(Base.OffsetTimeOriginal, exif.get(Base.OffsetTimeOriginal)),
    )

    software = _software_text(exif.get(Base.Software))
    source = "EXIF Software"
    if not software and image.format == "PNG":
        software = _software_text(image.info.get("Software"))
        source = "PNG Software"
    software_check = (
        (
            "Software metadata",
            "Observed",
            f"{source}: {software}. This tag can reflect normal processing.",
        )
        if software
        else ("Software metadata", "Not available", "No readable software tag is available.")
    )
    return [
        ("EXIF metadata", "Present" if has_exif else "Not available", exif_detail),
        orientation_check,
        capture,
        software_check,
    ]


def _capture_time(value: object, offset: object) -> tuple[str, str, str]:
    tag = "Capture time"
    if value is None or (isinstance(value, str) and not value.strip(" \x00")):
        return (tag, "Not available", "No EXIF DateTimeOriginal value is available.")
    try:
        if not isinstance(value, str) or len(value) > 20:
            raise ValueError
        capture = datetime.strptime(value.strip(" \x00"), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return (tag, "Not available", "The EXIF capture timestamp could not be read.")

    detail = f"EXIF DateTimeOriginal: {capture.isoformat(sep=' ')}."
    if isinstance(offset, str) and re.fullmatch(r"[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]", offset):
        detail += f" Recorded offset UTC{offset}."
    else:
        detail += " No usable UTC offset was recorded."
    return (tag, "Observed", detail)


def _software_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    # Keep the embedded label short and on one line.
    bounded = "".join(char if char.isprintable() else " " for char in value[:120])
    text = " ".join(bounded.split())
    return text + "…" if text and len(value) > 120 else text
