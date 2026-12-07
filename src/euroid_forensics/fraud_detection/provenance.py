"""Local file observations; never an authenticity or fraud decision."""

import hashlib
import io

from PIL import Image


def inspect_file(data: bytes, expected_sha256: str) -> dict:
    """Inspect original stored bytes, without uploading or changing the evidence."""
    digest = hashlib.sha256(data).hexdigest()
    matches = digest == expected_sha256
    checks = [
        (
            "Stored file integrity",
            "Consistent" if matches else "Review",
            "SHA-256 matches the stored upload snapshot."
            if matches
            else "SHA-256 differs from the stored snapshot; evidence integrity needs review.",
        ),
    ]
    if not matches:
        return {"status": "Inconclusive", "checks": checks}
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in {"JPEG", "PNG"}:
                raise ValueError("Unsupported format")
            if image.width * image.height > 24_000_000:
                raise ValueError("Image exceeds pixel limit")
            exif = image.getexif()
            checks.extend(
                [
                    (
                        "File format",
                        "Observed",
                        f"{image.format} · {image.width} × {image.height} px",
                    ),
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
        with Image.open(io.BytesIO(data)) as verifier:
            verifier.verify()
            checks.append(
                (
                    "File structure",
                    "Readable",
                    "Image container passed the decoder verification check.",
                )
            )
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        checks.append(
            ("File structure", "Review", "Image could not be verified by the local decoder.")
        )
    checks.extend(
        [
            ("Signed provenance (C2PA)", "Not run", "No configured signature verifier."),
            ("Learned tamper localization", "Not run", "No validated model configured."),
        ]
    )
    return {"status": "Inconclusive", "checks": checks}
