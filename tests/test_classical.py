import io
import json
from copy import deepcopy
from threading import Event

import numpy as np
import pytest
from PIL import Image

from euroid_forensics.fraud_detection.classical import (
    TOOLS,
    diagnostic_grid,
    inspect_classical,
    validated_rows,
)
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
        assert all(r["status"] == "Not applicable" for r in rows[:2])
    else:
        assert rows[0]["status"] == "Descriptive only"
        assert rows[2]["status"] == "Descriptive only"
    assert rows[2]["status"] == "Descriptive only"
    assert rows[3]["status"] == "Descriptive only"
    assert len(json.dumps(report, allow_nan=False)) < 65536
    for index in (2, 3):
        rect, values = diagnostic_grid(report, asset.sha256, index, asset.width, asset.height)
        assert values.ndim == 2
        assert np.isfinite(values).all()
        assert len(rect) == 4
        assert not diagnostic_grid(report, "0" * 64, index, asset.width, asset.height)
        corrupt = deepcopy(report)
        corrupt["results"][index]["grid"]["rect"][0] = -1
        assert diagnostic_grid(corrupt, asset.sha256, index, asset.width, asset.height) is None
    if fmt == "PNG":
        assert "not evidence of JPEG history" in rows[2]["observation"]
    assert rows[5]["status"] == "Descriptive only"
    checks = inspect_file(data, asset.sha256, asset=asset)["checks"]
    assert any(r[0] == "Card region quality" for r in checks)
    cancelled = Event()
    cancelled.set()
    with pytest.raises(AnalysisCancelled):
        inspect_classical(data, asset, cancelled)


def test_classical_map_window_renders_synthetic_grid(qtbot):
    from euroid_forensics.image_processing.loading import ImageAsset
    from euroid_forensics.ui.classical_map import ClassicalMapDialog

    asset = ImageAsset("synthetic.png", "a" * 64, np.zeros((80, 120, 3), dtype=np.uint8))
    grid = np.arange(12, dtype=np.float32).reshape(3, 4)
    dialog = ClassicalMapDialog(asset, "Diagnostic", (10, 5, 80, 60), grid, "Test units")
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.map_label.pixmap().isNull()
    assert dialog.original.asset is asset
    assert dialog.original.region.width == 80
    assert dialog.map_label.pixmap().width() == 360
