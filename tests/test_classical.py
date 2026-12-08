import io
import json
from copy import deepcopy
from threading import Event

import numpy as np
import pytest
from PIL import Image

from euroid_forensics.fraud_detection.classical import (
    TOOLS,
    diagnostic_details,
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


def test_details_are_source_bound_and_renderable(qtbot):
    from euroid_forensics.ui.classical_map import ClassicalDetailsDialog

    rng = np.random.default_rng(19)
    pixels = rng.integers(0, 256, (256, 320, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(pixels).save(buf, format="PNG")
    data = buf.getvalue()
    asset = decode_image(data, "abstract.png")
    report = inspect_classical(data, asset, Event())
    for index in (4, 5):
        details = diagnostic_details(report, asset.sha256, index, asset.width, asset.height)
        assert details is not None
        assert diagnostic_details(report, "0" * 64, index, asset.width, asset.height) is None
        dialog = ClassicalDetailsDialog(asset, TOOLS[index], details)
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.wait(20)
        assert dialog.original.asset is asset
        assert not dialog.grab().isNull()
    invalid = deepcopy(report)
    invalid["results"][4]["pairs"] = [[-1, 0, 20, 20]]
    assert diagnostic_details(invalid, asset.sha256, 4, asset.width, asset.height) is None
    invalid = deepcopy(report)
    invalid["results"][5]["spectra"][0]["values"] = [float("nan")]
    assert diagnostic_details(invalid, asset.sha256, 5, asset.width, asset.height) is None
    assert len(json.dumps(report, allow_nan=False)) < 65536


def test_classical_coverage_benchmark(tmp_path):
    import csv

    from euroid_forensics.fraud_detection.dataset_lab import benchmark_classical

    records = []
    for label in (0, 1):
        path = tmp_path / f"abstract-{label}.png"
        pixels = np.random.default_rng(label).integers(0, 256, (128, 160, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(path)
        records.append((path, str(label) * 64, label))
    out = tmp_path / "coverage.csv"
    result = benchmark_classical(records, out, Event(), lambda *_: None, Event())
    assert result["attempted"] == 2
    assert result["tools"][TOOLS[0]][0] == {"Not applicable": 1}
    assert result["tools"][TOOLS[2]][1] == {"Descriptive only": 1}
    with out.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 12
    assert "score" not in rows[0]
    with pytest.raises(FileExistsError):
        benchmark_classical(records, out, Event(), lambda *_: None, Event())
