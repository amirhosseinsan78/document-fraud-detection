"""Local file observations; never an authenticity or fraud decision."""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

from euroid_forensics.fraud_detection.classical import card_region_quality
from euroid_forensics.fraud_detection.signed_provenance import (
    BINDING_MISMATCH_EVIDENCE,
    C2PA_CHECK,
    INVALID_SIGNATURE,
    NOT_VERIFIED,
    validate_signed_provenance,
)
from euroid_forensics.image_processing.loading import (
    MAX_BYTES,
    ImageAsset,
    open_supported_image,
    verify_image_container,
)
from euroid_forensics.image_processing.metadata import metadata_checks
from euroid_forensics.image_processing.png_integrity import (
    PNG_CHECK,
    PNG_SIGNATURE,
    inspect_png_container,
)
from euroid_forensics.image_processing.quality import assess_quality

FILE_CHECK_VERSION = 8
PHOTO_QUALITY_RETAKE = "Consider retake"
FILE_REVIEW_ORDER = (
    "Integrity blocked",
    "High provenance alert",
    "Replacement needed",
    "Provenance review",
    "Photo quality review",
)
QUALITY_CHECKS = {"Sharpness", "Lighting", "Contrast"}
REPLACEMENT_CHECKS = {"File size", "Stored photo", "File structure", PNG_CHECK}


@dataclass(frozen=True)
class FileReviewSummary:
    priority: str
    c2pa_status: str
    row_priorities: tuple[str, ...]


def summarize_file_checks(
    checks: Sequence[Sequence[str]],
    *,
    version: int | None = None,
    binding_mismatch: bool = False,
) -> FileReviewSummary:
    """Prioritize the recorded findings for the KTP pilot intake."""
    priorities = []
    c2pa_status = "Not run"
    for name, status, evidence in checks:
        priority = ""
        if name == "Stored file integrity" and status == "Review":
            priority = "Integrity blocked"
        elif name in REPLACEMENT_CHECKS and status == "Review":
            priority = "Replacement needed"
        elif name == C2PA_CHECK:
            c2pa_status = status
            if status == INVALID_SIGNATURE:
                # Version 5 reports saved the binding outcome only as this exact message.
                known_mismatch = binding_mismatch or (
                    version == 5 and evidence == BINDING_MISMATCH_EVIDENCE
                )
                priority = "High provenance alert" if known_mismatch else "Provenance review"
        elif name in QUALITY_CHECKS and status == PHOTO_QUALITY_RETAKE:
            priority = "Photo quality review"
        priorities.append(priority)
    highest = next((level for level in FILE_REVIEW_ORDER if level in priorities), "No file alerts")
    return FileReviewSummary(highest, c2pa_status, tuple(priorities))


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
    png_check = inspect_png_container(data) if data.startswith(PNG_SIGNATURE) else None
    if png_check is not None:
        checks.append(png_check)
    try:
        with open_supported_image(data) as image:
            mime_type = "image/jpeg" if image.format == "JPEG" else "image/png"
            checks.append(
                ("File format", "Observed", f"{image.format} · {image.width} × {image.height} px")
            )
            image.load()
            metadata = metadata_checks(image)
        # Container verification can check data (such as PNG checksums) that load ignores.
        verify_image_container(data)
        if png_check is not None and png_check[1] != "Readable":
            raise ValueError("PNG container did not pass the structural health check.")
        checks.extend(metadata)
        checks.append(("File structure", "Readable", "Container verified and all pixels decoded."))
    except ValueError as exc:
        checks.append(("File structure", "Review", str(exc)))
        checks.append((C2PA_CHECK, NOT_VERIFIED, "The stored image failed file validation."))
    else:
        if asset is not None and asset.sha256 == digest:
            checks.extend(_photo_quality_checks(asset))
            checks.append(card_region_quality(asset))
        signature = validate_signed_provenance(data, mime_type)
        checks.append((C2PA_CHECK, signature.status, signature.evidence))
        if signature.binding_mismatch:
            report["c2pa_binding_mismatch"] = True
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
