import hashlib
import io

import pytest
from PIL import Image

from euroid_forensics.fraud_detection.provenance import inspect_file


def image_bytes(format="JPEG", size=(200, 120), **options):
    output = io.BytesIO()
    Image.new("RGB", size, "blue").save(output, format=format, **options)
    return output.getvalue()


@pytest.mark.parametrize("format", ["JPEG", "PNG"])
def test_local_file_observations_never_assert_authenticity(format):
    data = image_bytes(format)
    result = inspect_file(data, hashlib.sha256(data).hexdigest())
    checks = {name: status for name, status, _ in result["checks"]}
    assert result["status"] == "Inconclusive"
    assert checks["Stored file integrity"] == "Consistent"
    assert checks["File structure"] == "Readable"
    assert "Learned tamper localization" not in checks
    assert checks["Signed provenance (C2PA)"] == "Not run"


def test_changed_snapshot_and_invalid_file():
    data = b"not a photo"
    result = inspect_file(data, "0" * 64)
    assert result["checks"][0][1] == "Review"
    assert len(result["checks"]) == 1
    result = inspect_file(data, hashlib.sha256(data).hexdigest())
    assert ("File structure", "Review") in [(a, b) for a, b, _ in result["checks"]]
    assert result["status"] == "Inconclusive"


def test_file_checks_reject_truncated_jpeg_with_matching_hash():
    data = image_bytes()[:-16]
    with Image.open(io.BytesIO(data)) as image:
        image.verify()

    report = inspect_file(data, hashlib.sha256(data).hexdigest())
    assert (
        "File structure",
        "Review",
        "Image is corrupt or incomplete. The decoder could not read it.",
    ) in report["checks"]


def test_file_checks_reject_bad_png_chunk_checksum_even_if_pixels_decode():
    data = bytearray(image_bytes("PNG"))
    chunk = data.index(b"IDAT")
    checksum = chunk + 4 + int.from_bytes(data[chunk - 4 : chunk], "big")
    data[checksum] ^= 1
    data = bytes(data)
    with Image.open(io.BytesIO(data)) as image:
        image.load()

    report = inspect_file(data, hashlib.sha256(data).hexdigest())
    assert any(
        name == "File structure" and status == "Review" for name, status, _ in report["checks"]
    )


@pytest.mark.parametrize(
    "data,reason",
    [
        (image_bytes("BMP"), "Detected format: BMP"),
        (image_bytes(size=(10, 10)), "10 × 10 px"),
        (
            image_bytes(
                "PNG",
                save_all=True,
                append_images=[Image.new("RGB", (200, 120), "red")],
                duration=100,
            ),
            "multi-frame",
        ),
    ],
)
def test_file_checks_use_intake_format_dimension_and_frame_limits(data, reason):
    report = inspect_file(data, hashlib.sha256(data).hexdigest())
    status, evidence = next(
        (status, text) for name, status, text in report["checks"] if name == "File structure"
    )
    assert status == "Review"
    assert reason in evidence
