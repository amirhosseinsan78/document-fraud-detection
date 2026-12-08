import io
from threading import Event

import numpy as np
import pytest
from PIL import Image

from euroid_forensics.fraud_detection.classical import TOOLS, inspect_classical, validated_rows
from euroid_forensics.fraud_detection.provenance import inspect_file
from euroid_forensics.image_processing.loading import decode_image
from euroid_forensics.services import AnalysisCancelled


@pytest.mark.parametrize("fmt", ["JPEG", "PNG"])
def test_classical_source_bound_descriptive_results(fmt):
    rng = np.random.default_rng(32)
    image = Image.fromarray(rng.integers(0, 256, (256, 320, 3), dtype=np.uint8))
    buf = io.BytesIO()
    image.save(buf, format=fmt)
    data = buf.getvalue()
    asset = decode_image(data, "synthetic." + fmt.lower())
    before = asset.bgr.copy()
    report = inspect_classical(data, asset, Event())
    rows = validated_rows(report, asset.sha256)
    assert [r["tool"] for r in rows] == list(TOOLS)
    assert all(r["limitation"] for r in rows)
    assert not validated_rows(report, "0" * 64)
    assert np.array_equal(before, asset.bgr)
    if fmt == "PNG":
        assert all(r["status"] == "Not applicable" for r in rows[:3])
    else:
        assert rows[0]["status"] == "Descriptive only"
        assert rows[2]["status"] == "Descriptive only"
    assert rows[3]["status"] == "Descriptive only"
    assert rows[5]["status"] == "Descriptive only"
    checks = inspect_file(data, asset.sha256, asset=asset)["checks"]
    assert any(r[0] == "Card region quality" for r in checks)
    cancelled = Event()
    cancelled.set()
    with pytest.raises(AnalysisCancelled):
        inspect_classical(data, asset, cancelled)
