import hashlib
import io

import cv2
import numpy as np
import pytest
from PIL import Image

from euroid_forensics.fraud_detection.provenance import inspect_file
from euroid_forensics.image_processing.loading import decode_image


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

    asset = decode_image(data, "bad-checksum.png")
    report = inspect_file(data, asset.sha256, asset=asset)
    assert any(
        name == "File structure" and status == "Review" for name, status, _ in report["checks"]
    )
    assert not any(name in {"Sharpness", "Lighting", "Contrast"} for name, _, _ in report["checks"])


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


@pytest.mark.parametrize(
    "condition, expected_flags",
    [
        ("clear", {}),
        ("blurred", {"Sharpness": "tap to focus on the NIK"}),
        ("dark", {"Lighting": "brighter, even light"}),
        ("bright", {"Lighting": "avoid direct flash"}),
        ("low_contrast", {"Contrast": "text may blend"}),
        ("clipped", {"Lighting": "adjust the lighting or camera angle"}),
    ],
)
def test_file_checks_report_quality_of_the_saved_photo(assets, condition, expected_flags):
    original = assets["front"].bgr
    if condition == "blurred":
        photo = cv2.GaussianBlur(original, (41, 41), 12)
    elif condition == "dark":
        photo = cv2.convertScaleAbs(original, alpha=0.25)
    elif condition == "bright":
        photo = cv2.convertScaleAbs(original, alpha=0.25, beta=200)
    elif condition == "low_contrast":
        photo = cv2.convertScaleAbs(original, alpha=0.15, beta=105)
    elif condition == "clipped":
        photo = np.copy(original)
        photo[:, : 2 * photo.shape[1] // 5] = 255
    else:
        photo = original
    ok, encoded = cv2.imencode(".png", photo)
    assert ok
    data = encoded.tobytes()
    asset = decode_image(data, "synthetic.png")
    report = inspect_file(data, asset.sha256, asset=asset)

    quality = {name: (status, evidence) for name, status, evidence in report["checks"]}
    assert report["status"] == "Inconclusive"
    assert quality["File structure"][0] == "Readable"
    assert quality.keys() >= {"Sharpness", "Lighting", "Contrast"}
    for name, guidance in expected_flags.items():
        assert quality[name][0] == "Consider retake"
        assert guidance in quality[name][1]
    if condition == "clear":
        assert all(
            quality[name][0] == "Within pilot range"
            for name in ("Sharpness", "Lighting", "Contrast")
        )


@pytest.mark.parametrize("mismatch", ["asset", "upload hash"])
def test_file_checks_skip_quality_for_another_photo(mismatch):
    data = image_bytes("JPEG")
    if mismatch == "asset":
        asset = decode_image(image_bytes("PNG"), "other.png")
        expected_hash = hashlib.sha256(data).hexdigest()
    else:
        asset = decode_image(data, "stored.jpg")
        expected_hash = "0" * 64
    report = inspect_file(data, expected_hash, asset=asset)
    assert not any(name in {"Sharpness", "Lighting", "Contrast"} for name, _, _ in report["checks"])
