"""Local file observations; never an authenticity or fraud decision."""

import hashlib

from euroid_forensics.image_processing.loading import (
    MAX_BYTES,
    ImageAsset,
    open_supported_image,
    verify_image_container,
)
from euroid_forensics.image_processing.quality import assess_quality

FILE_CHECK_VERSION = 3
PHOTO_QUALITY_RETAKE = "Consider retake"


def inspect_file(
    data: bytes | None,
    expected_sha256: str,
    *,
    stored_size: int | None = None,
    asset: ImageAsset | None = None,
) -> dict:
    """Inspect stored bytes and optionally measure their already decoded full image."""
    checks = []
    report = {"version": FILE_CHECK_VERSION, "status": "Inconclusive", "checks": checks}
    size = len(data) if data is not None else stored_size
    if size is not None and size > MAX_BYTES:
        checks.append(("File size", "Review", "The stored photo exceeds the 25 MiB file limit."))
        return report
    if not data:
        checks.append(("Stored photo", "Review", "The saved photo is missing or empty."))
        return report

    digest = hashlib.sha256(data).hexdigest()
    matches = digest == expected_sha256
    checks.append(
        (
            "Stored file integrity",
            "Consistent" if matches else "Review",
            "SHA-256 matches the stored upload snapshot."
            if matches
            else "SHA-256 differs from the stored snapshot; evidence integrity needs review.",
        )
    )
    if not matches:
        return report
    try:
        with open_supported_image(data) as image:
            checks.append(
                ("File format", "Observed", f"{image.format} · {image.width} × {image.height} px")
            )
            image.load()
            exif = image.getexif()
            checks.extend(
                [
                    (
                        "EXIF metadata",
                        "Present" if exif else "Not available",
                        "Unsigned metadata is contextual information, not proof of provenance.",
                    ),
                    (
                        "Software metadata",
                        "Present"
                        if exif.get(305) or image.info.get("Software")
                        else "Not available",
                        "Software metadata may reflect normal processing or editing; it does not establish tampering.",
                    ),
                ]
            )
        # Container verification can check data (such as PNG checksums) that load ignores.
        verify_image_container(data)
        checks.append(("File structure", "Readable", "Container verified and all pixels decoded."))
    except ValueError as exc:
        checks.append(("File structure", "Review", str(exc)))
    else:
        if asset is not None and asset.sha256 == digest:
            checks.extend(_photo_quality_checks(asset))
    checks.append(("Signed provenance (C2PA)", "Not run", "No configured signature verifier."))
    return report


def _photo_quality_checks(asset: ImageAsset) -> list[tuple[str, str, str]]:
    metrics, _, findings = assess_quality(asset)
    flags = {finding.code for finding in findings if finding.severity == "warning"}
    within_range = "Within pilot range"

    sharpness = (
        f"Detail measure {metrics['laplacian_variance']:.1f} "
        f"(pilot minimum {metrics['laplacian_variance_min']:g})."
    )
    if "low_detail" in flags:
        sharpness += (
            " Fine card details may be hard to read. Hold the camera steady "
            "and tap to focus on the NIK and printed text."
        )

    lighting = (
        f"Average brightness {metrics['mean_luminance']:.1f}/255 "
        f"(pilot range {metrics['mean_luminance_min']:g}–{metrics['mean_luminance_max']:g})."
    )
    if "underexposed" in flags:
        lighting += " The photo is very dark. Move to brighter, even light."
    elif "overexposed" in flags:
        lighting += " The photo is very bright. Use softer light and avoid direct flash."
    if "clipping" in flags:
        lighting += (
            f" Near-black area {metrics['dark_fraction']:.0%}, "
            f"near-white area {metrics['bright_fraction']:.0%}. "
            "If card details are obscured, adjust the lighting or camera angle."
        )

    contrast = (
        f"Brightness variation {metrics['contrast_std']:.1f}/255 "
        f"(pilot minimum {metrics['contrast_std_min']:g})."
    )
    if "low_contrast" in flags:
        contrast += (
            " Printed text may blend into the card. Use even light and avoid shadows "
            "and reflections across the text."
        )

    return [
        ("Sharpness", PHOTO_QUALITY_RETAKE if "low_detail" in flags else within_range, sharpness),
        (
            "Lighting",
            PHOTO_QUALITY_RETAKE
            if flags.intersection({"underexposed", "overexposed", "clipping"})
            else within_range,
            lighting,
        ),
        ("Contrast", PHOTO_QUALITY_RETAKE if "low_contrast" in flags else within_range, contrast),
    ]
