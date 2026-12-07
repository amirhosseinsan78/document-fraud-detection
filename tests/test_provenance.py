import hashlib
import io

import pytest
from PIL import Image

from euroid_forensics.fraud_detection.provenance import inspect_file


@pytest.mark.parametrize("format", ["JPEG", "PNG"])
def test_local_file_observations_never_assert_authenticity(format):
    output = io.BytesIO()
    Image.new("RGB", (200, 120), "blue").save(output, format=format)
    data = output.getvalue()
    result = inspect_file(data, hashlib.sha256(data).hexdigest())
    checks = {name: status for name, status, _ in result["checks"]}
    assert result["status"] == "Inconclusive"
    assert checks["Stored file integrity"] == "Consistent"
    assert checks["File structure"] == "Readable"
    assert checks["Learned tamper localization"] == "Not run"
    assert checks["Signed provenance (C2PA)"] == "Not run"


def test_changed_snapshot_and_invalid_file():
    data = b"not a photo"
    result = inspect_file(data, "0" * 64)
    assert result["checks"][0][1] == "Review"
    assert len(result["checks"]) == 1
    result = inspect_file(data, hashlib.sha256(data).hexdigest())
    assert ("File structure", "Review") in [(a, b) for a, b, _ in result["checks"]]
    assert result["status"] == "Inconclusive"
