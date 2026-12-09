import hashlib
import io

import cv2
import numpy as np
import pytest
from PIL import Image
from PIL.ExifTags import IFD, Base
from PIL.PngImagePlugin import PngInfo

from euroid_forensics.fraud_detection.provenance import inspect_file, summarize_file_checks
from euroid_forensics.fraud_detection.signed_provenance import (
    BINDING_MISMATCH_EVIDENCE,
    C2PA_CHECK,
)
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
    assert checks["Signed provenance (C2PA)"] == "Unsigned"
    for name in ("EXIF metadata", "Image orientation", "Capture time", "Software metadata"):
        assert checks[name] == "Not available"
    assert "Review" not in checks.values()


@pytest.mark.parametrize("format", ["JPEG", "PNG"])
def test_file_checks_report_embedded_orientation_capture_time_and_software(format):
    exif = Image.Exif()
    exif[Base.Orientation] = 6
    exif[Base.Software] = "Synthetic Camera 2.0"
    exif[Base.DateTime] = "2025:02:04 15:20:00"
    exif[IFD.Exif] = {
        Base.DateTimeOriginal: "2025:02:03 14:23:45",
        Base.OffsetTimeOriginal: "+07:00",
        Base.BodySerialNumber: "PRIVATE-SERIAL-123",
    }
    data = image_bytes(format, exif=exif)
    report = inspect_file(data, hashlib.sha256(data).hexdigest())
    checks = {name: (status, evidence) for name, status, evidence in report["checks"]}

    assert checks["EXIF metadata"][0] == "Present"
    assert checks["Image orientation"] == ("Observed", "Rotate 90° clockwise (stored value 6).")
    assert checks["Capture time"][0] == "Observed"
    assert "EXIF DateTimeOriginal: 2025-02-03 14:23:45" in checks["Capture time"][1]
    assert "UTC+07:00" in checks["Capture time"][1]
    assert checks["Software metadata"][0] == "Observed"
    assert "EXIF Software: Synthetic Camera 2.0" in checks["Software metadata"][1]
    assert "PRIVATE-SERIAL-123" not in repr(report)
    assert "2025-02-04" not in repr(report)


def test_file_checks_use_png_software_without_exif_and_bound_its_display():
    info = PngInfo()
    info.add_text("Software", "PNG\nEditor " + "x" * 130)
    info.add_text("Creation Time", "2025-02-03 14:23:45")
    data = image_bytes("PNG", pnginfo=info)
    report = inspect_file(data, hashlib.sha256(data).hexdigest())
    checks = {name: (status, evidence) for name, status, evidence in report["checks"]}

    assert checks["EXIF metadata"][0] == "Not available"
    assert checks["Capture time"][0] == "Not available"
    status, evidence = checks["Software metadata"]
    assert status == "Observed"
    assert evidence.startswith("PNG Software: PNG Editor ")
    assert "…" in evidence
    assert "\n" not in evidence
    assert "x" * 130 not in evidence


@pytest.mark.parametrize(
    "recorded_time, expected_status, expected_evidence",
    [
        ("2025:02:03 14:23:45", "Observed", "No usable UTC offset"),
        ("2025:02:31 14:23:45", "Not available", "could not be read"),
        ("    :  :     :  :  ", "Not available", "could not be read"),
        (None, "Not available", "No EXIF DateTimeOriginal"),
    ],
)
def test_file_checks_do_not_infer_capture_time_or_timezone(
    recorded_time, expected_status, expected_evidence
):
    exif = Image.Exif()
    exif[Base.Orientation] = 9
    exif[Base.DateTime] = "2025:02:04 15:20:00"
    if recorded_time is not None:
        exif[IFD.Exif] = {Base.DateTimeOriginal: recorded_time}
    data = image_bytes(exif=exif)
    report = inspect_file(data, hashlib.sha256(data).hexdigest())
    checks = {name: (status, evidence) for name, status, evidence in report["checks"]}

    assert checks["File structure"][0] == "Readable"
    assert checks["Image orientation"][0] == "Not available"
    assert checks["Capture time"][0] == expected_status
    assert expected_evidence in checks["Capture time"][1]
    assert "2025-02-04" not in repr(report)
    assert all(status != "Review" for status, _ in checks.values())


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
    assert not any(name == "EXIF metadata" for name, _, _ in report["checks"])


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


@pytest.mark.parametrize(
    "status",
    [None, "Not run", "Not verified", "Unsigned", "Signer untrusted", "Valid signature"],
)
def test_file_review_keeps_c2pa_coverage_and_metadata_neutral_for_ktp(status):
    checks = [
        ("Stored file integrity", "Consistent", "Matches stored snapshot."),
        ("EXIF metadata", "Not available", "No embedded EXIF."),
        ("Software metadata", "Observed", "Synthetic editor."),
        ("File structure", "Readable", "Image decoded."),
    ]
    if status is not None:
        checks.append((C2PA_CHECK, status, "Recorded C2PA evidence."))
    result = summarize_file_checks(checks)
    assert result.priority == "No file alerts"
    assert result.c2pa_status == (status or "Not run")
    assert not any(result.row_priorities)


@pytest.mark.parametrize(
    "new_finding, binding_mismatch, expected",
    [
        (None, False, "Photo quality review"),
        (
            (C2PA_CHECK, "Invalid signature", "Certificate validity problem"),
            False,
            "Provenance review",
        ),
        (("File structure", "Review", "Image could not be decoded"), False, "Replacement needed"),
        (
            (C2PA_CHECK, "Invalid signature", "Recorded binding error"),
            True,
            "High provenance alert",
        ),
        (("Stored file integrity", "Review", "Snapshot mismatch"), False, "Integrity blocked"),
    ],
)
def test_file_review_ranks_findings_and_keeps_each_row_priority(
    new_finding, binding_mismatch, expected
):
    checks = [
        ("Lighting", "Consider retake", "Too dark."),
        ("Contrast", "Consider retake", "Too little contrast."),
    ]
    if new_finding is not None:
        checks.insert(1, new_finding)

    result = summarize_file_checks(checks, binding_mismatch=binding_mismatch)
    assert result.priority == expected
    assert result.row_priorities[0] == "Photo quality review"
    assert result.row_priorities[-1] == "Photo quality review"
    if new_finding is not None:
        assert result.row_priorities[1] == expected


def test_file_review_reads_v5_binding_mismatch_from_saved_evidence():
    checks = [(C2PA_CHECK, "Invalid signature", BINDING_MISMATCH_EVIDENCE)]
    assert summarize_file_checks(checks, version=5).priority == "High provenance alert"
    assert summarize_file_checks(checks, version=6).priority == "Provenance review"


def test_png_container_health_report_is_format_specific():
    from euroid_forensics.image_processing.png_integrity import PNG_CHECK

    for fmt in ("PNG", "JPEG"):
        data = image_bytes(fmt)
        result = inspect_file(data, hashlib.sha256(data).hexdigest())
        checks = {name: status for name, status, _ in result["checks"]}
        assert (PNG_CHECK in checks) == (fmt == "PNG")
        if fmt == "PNG":
            assert checks[PNG_CHECK] == "Readable"
        assert result["status"] == "Inconclusive"


@pytest.mark.parametrize("damage", ["truncated", "checksum", "trailing"])
def test_png_container_health_reports_corrupt_synthetic_files(damage):
    from euroid_forensics.image_processing.png_integrity import PNG_CHECK

    original = image_bytes("PNG")
    if damage == "truncated":
        data = original[:-2]
    elif damage == "checksum":
        changed = bytearray(original)
        changed[-1] ^= 1
        data = bytes(changed)
    else:
        data = original + b"test"
    result = inspect_file(data, hashlib.sha256(data).hexdigest())
    checks = {name: status for name, status, _ in result["checks"]}
    assert checks[PNG_CHECK] == "Review"
    assert checks["File structure"] == "Review"
    assert checks[C2PA_CHECK] == "Not verified"
    assert summarize_file_checks(result["checks"]).priority == "Replacement needed"
    assert result["status"] == "Inconclusive"
