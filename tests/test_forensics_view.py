import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from euroid_forensics.fraud_detection.visualization import render_map
from euroid_forensics.image_processing.loading import ImageAsset
from euroid_forensics.ui.forensics_view import ForensicsView


def test_fixed_scale_overlay_and_alignment():
    source = np.full((48, 64, 3), 128, dtype=np.uint8)
    asset = ImageAsset("synthetic.jpg", "a" * 64, source)
    values = np.full((48, 64), 0.5, dtype=np.float32)
    overlay = render_map(asset, values, "overlay", 0)
    assert np.array_equal(overlay.bgr, source)
    confidence = render_map(asset, values, "confidence")
    assert np.all(confidence.bgr == 128)
    assert np.all(source == 128)
    with pytest.raises(ValueError):
        render_map(asset, np.zeros((64, 48)), "overlay")
    with pytest.raises(ValueError):
        render_map(asset, np.full((48, 64), np.nan), "overlay")


def test_viewer_preserves_original_and_requires_matching_hash(qtbot):
    asset = ImageAsset("synthetic.jpg", "a" * 64, np.zeros((48, 64, 3), dtype=np.uint8))
    result = {
        "model": "TruFor",
        "status": "Experimental result",
        "source_sha256": asset.sha256,
        "localization": np.full((48, 64), 0.5),
        "confidence_map": np.full((48, 64), 0.75),
    }
    viewer = ForensicsView()
    qtbot.addWidget(viewer)
    viewer.set_results(asset, [result])
    assert viewer.model.count() == 2
    assert viewer.model.currentData() == "TruFor"
    assert viewer.mode.currentData() == "overlay"
    viewer.opacity.setValue(72)
    assert viewer.opacity_label.text() == "Overlay opacity: 72%"
    viewer.mode.setCurrentIndex(viewer.mode.findData("confidence"))
    assert np.all(viewer.viewer.asset.bgr == 191)
    viewer.set_results(asset, [{**result, "source_sha256": "wrong"}])
    assert viewer.model.count() == 2
    assert not viewer.mode.isEnabled()
    assert not viewer.opacity.isEnabled()
    assert viewer.viewer.asset is asset


def test_forensic_view_zoom_survives_mode_and_opacity_changes(qtbot):
    asset = ImageAsset("synthetic.jpg", "b" * 64, np.zeros((1280, 964, 3), dtype=np.uint8))
    result = {
        "model": "TruFor",
        "status": "Experimental result",
        "source_sha256": asset.sha256,
        "localization": np.full((1280, 964), 0.5, dtype=np.float32),
        "confidence_map": np.full((1280, 964), 0.75, dtype=np.float32),
    }
    view = ForensicsView()
    qtbot.addWidget(view)
    view.resize(1200, 500)
    view.show()
    view.set_results(asset, [result])
    qtbot.wait(50)
    view.actual_size.click()
    view.zoom_in.click()
    assert view.viewer.transform().m11() == pytest.approx(1.25)
    view.opacity.setValue(75)
    assert view.viewer.transform().m11() == pytest.approx(1.25)
    view.mode.setCurrentIndex(view.mode.findData("confidence"))
    assert view.viewer.transform().m11() == pytest.approx(1.25)
    view.fit_width.click()
    qtbot.wait(50)
    assert abs(view.viewer.transform().m11() * asset.width - view.viewer.viewport().width()) <= 35
    view.fit.click()
    assert view.viewer.transform().m11() * asset.height <= view.viewer.viewport().height()


def test_opacity_does_not_move_image_or_recreate_scene(qtbot):
    asset = ImageAsset("synthetic.jpg", "c" * 64, np.zeros((1280, 964, 3), dtype=np.uint8))
    result = {
        "model": "TruFor",
        "status": "Experimental result",
        "source_sha256": asset.sha256,
        "localization": np.full((1280, 964), 0.6, dtype=np.float32),
    }
    view = ForensicsView()
    qtbot.addWidget(view)
    view.resize(1200, 500)
    view.show()
    view.set_results(asset, [result])
    view.fit_width.click()
    view.viewer.centerOn(400, 700)
    qtbot.wait(50)
    item = view.viewer._pixmap
    center = view.viewer.mapToScene(view.viewer.viewport().rect().center())
    transform = view.viewer.transform()
    for value in (0, 10, 100, 1, 99, 45):
        view.opacity.setValue(value)
        qtbot.wait(10)
        assert view.viewer._pixmap is item
        assert view.viewer.transform() == transform
        assert view.viewer.mapToScene(view.viewer.viewport().rect().center()) == center


def test_viewer_ignores_out_of_range_saved_model_score(qtbot):
    asset = ImageAsset("synthetic.jpg", "a" * 64, np.zeros((48, 64, 3), dtype=np.uint8))
    saved = {"status": "Experimental result", "source_sha256": asset.sha256}
    view = ForensicsView()
    qtbot.addWidget(view)
    view.set_results(
        asset,
        [
            {**saved, "model": "DiffNet", "score": 10**400},
            {**saved, "model": "TruFor", "score": 0.75},
        ],
    )
    assert "TruFor 75.00/100" in view.comparison_note.text()
    assert "Score comparison requires both models." in view.comparison_note.text()
    assert "Incomplete valid model evidence." in view.risk_note.text()
    assert view.viewer.asset is asset

def test_viewer_wheel_zooms_only_for_vertical_movement(qtbot):
    asset = ImageAsset("synthetic.jpg", "d" * 64, np.zeros((480, 640, 3), dtype=np.uint8))
    view = ForensicsView()
    qtbot.addWidget(view)
    view.resize(1200, 500)
    view.show()
    view.set_results(asset, [])
    viewer = view.viewer
    viewer.actual_size()
    qtbot.wait(20)

    def wheel(pixels, angles, phase=Qt.ScrollPhase.ScrollUpdate):
        viewport = viewer.viewport()
        position = viewport.rect().center()
        event = QWheelEvent(
            QPointF(position),
            QPointF(viewport.mapToGlobal(position)),
            QPoint(*pixels),
            QPoint(*angles),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            phase,
            False,
        )
        QApplication.sendEvent(viewport, event)
        return viewer.transform().m11()

    assert wheel((24, 0), (120, 0)) == pytest.approx(1)
    assert wheel((0, 0), (0, 0), Qt.ScrollPhase.ScrollEnd) == pytest.approx(1)
    assert wheel((0, 24), (0, 0)) == pytest.approx(1.2)
    assert wheel((0, 0), (0, -120)) == pytest.approx(1)
def test_switching_models_keeps_the_selected_comparison_view(qtbot):
    asset = ImageAsset("synthetic.jpg", "f" * 64, np.zeros((48, 64, 3), dtype=np.uint8))
    results = [
        {
            "model": name,
            "status": "Experimental result",
            "source_sha256": asset.sha256,
            "localization": np.full((48, 64), value),
        }
        for name, value in (("DiffNet", 0.25), ("TruFor", 0.75))
    ]
    results[1]["confidence_map"] = np.full((48, 64), 0.5)
    view = ForensicsView()
    qtbot.addWidget(view)
    view.set_results(asset, results)
    view.model.setCurrentIndex(view.model.findData("DiffNet"))
    assert view.mode.currentData() == "overlay"
    view.mode.setCurrentIndex(view.mode.findData("localization"))
    view.model.setCurrentIndex(view.model.findData("TruFor"))
    assert view.mode.currentData() == "localization"
    expected = render_map(asset, results[1]["localization"], "localization", 0.5)
    assert np.array_equal(view.viewer.asset.bgr, expected.bgr)

    view.mode.setCurrentIndex(view.mode.findData("confidence"))
    view.model.setCurrentIndex(view.model.findData("DiffNet"))
    assert view.mode.findData("confidence") == -1
    assert view.mode.currentData() == "overlay"
