"""Local file observations; never an authenticity or fraud decision."""

import hashlib

from euroid_forensics.image_processing.loading import (
    MAX_BYTES,
    open_supported_image,
    verify_image_container,
)

FILE_CHECK_VERSION = 2


def inspect_file(
    data: bytes | None, expected_sha256: str, *, stored_size: int | None = None
) -> dict:
    """Inspect original stored bytes, without uploading or changing the evidence."""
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
    checks.append(("Signed provenance (C2PA)", "Not run", "No configured signature verifier."))
    return report
