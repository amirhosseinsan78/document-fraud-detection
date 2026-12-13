from threading import Event

import cv2
import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from euroid_forensics.domain.models import Region
from euroid_forensics.ui.main_window import MainWindow


@pytest.fixture
def window(qtbot, tmp_path):
    window = MainWindow(tmp_path / "results.sqlite3")
    qtbot.addWidget(window)
    window.show_review()
    window.show()
    return window


def idle(qtbot, window):
    qtbot.waitUntil(lambda: window.worker is None, timeout=15000)


def test_full_demo_analysis_save_and_history(window, qtbot):
    assert not window.analyze_button.isEnabled()
    assert not window.save_button.isEnabled()
    qtbot.mouseClick(window.demo_button, Qt.MouseButton.LeftButton)
    idle(qtbot, window)
    assert set(window.assets) == {"front", "back"}
    qtbot.mouseClick(window.analyze_button, Qt.MouseButton.LeftButton)
    idle(qtbot, window)
    assert window.report is not None and len(window.report.sides) == 2
    assert "Authenticity not assessed" in window.summary.text()
    assert "Fraud detection" in window.findings.toPlainText()
    assert "not_run" in window.findings.toPlainText()
    qtbot.mouseClick(window.save_button, Qt.MouseButton.LeftButton)
    assert len(window.repository.list_reports()) == 1

    def inspect_history():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, QDialog)
        from PySide6.QtWidgets import QTextBrowser

        assert "Saved snapshot" in dialog.findChild(QTextBrowser).toPlainText()
        dialog.accept()

    QTimer.singleShot(50, inspect_history)
    window.show_history()
    window.views["front"].set_region(Region(140, 110, 300, 300))
    assert window.report is None and not window.save_button.isEnabled()
    assert not window.views["back"]._boundary


def test_file_dialog_front_png_and_back_jpeg(window, qtbot, tmp_path, monkeypatch, assets):
    paths = []
    for side, suffix in (("front", ".png"), ("back", ".jpg")):
        path = tmp_path / ("مصنوعی-" + side + suffix)
        ok, data = cv2.imencode(suffix, assets[side].bgr)
        assert ok
        path.write_bytes(data.tobytes())
        paths.append(path)
    for side, path in zip(("front", "back"), paths):
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, p=path: (str(p), ""))
        window.choose_image(side)
        idle(qtbot, window)
    assert set(window.assets) == {"front", "back"}
    assert window.assets["back"].filename.endswith(".jpg")
    before = window.assets["front"]
    bad = tmp_path / "broken.png"
    bad.write_bytes(b"invalid image")
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: messages.append(args[2]))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(bad), ""))
    window.choose_image("front")
    idle(qtbot, window)
    assert messages and window.assets["front"] is before


def test_roi_drag_after_zoom_uses_pixels_and_invalidates_result(window, qtbot, assets):
    window.accept_demo(assets)
    view = window.views["front"]
    view.fit_image()
    view.zoom(1.4)
    window.region_button.setChecked(True)
    window.toggle_selection()
    start = view.mapFromScene(500, 400)
    end = view.mapFromScene(250, 200)
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), pos=end)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert view.region is not None
    assert abs(view.region.x - 250) <= 3 and abs(view.region.y - 200) <= 3
    assert abs(view.region.width - 250) <= 4 and abs(view.region.height - 200) <= 4
    window.start_analysis()
    idle(qtbot, window)
    assert window.report.sides[0].region == view.region
    view.set_region(None)
    assert window.report is None
    window.clear_side()
    assert "front" not in window.assets and view.asset is None


def test_themes_and_zoom_controls(window, assets):
    window.accept_demo(assets)
    window.theme.setCurrentText("Light")
    assert QApplication.palette().window().color().lightness() > 200
    window.theme.setCurrentText("Dark")
    assert QApplication.palette().window().color().lightness() < 60
    view = window.current_view()
    before = view.transform().m11()
    view.zoom(1.25)
    assert view.transform().m11() > before
    view.fit_image()
    assert abs(view.transform().m11() - before) < 0.02


def test_cancellation_and_close_do_not_publish_partial_results(window, qtbot):
    started, release = Event(), Event()
    accepted = []

    def bounded_job(cancel):
        started.set()
        release.wait(5)
        return "should not be published"

    window.start_worker(bounded_job, accepted.append, "Testing cancellation")
    qtbot.waitUntil(started.is_set)
    assert not window.front_button.isEnabled()
    window.cancel_work()
    window.close()
    assert window.worker is not None  # Worker ownership survives the close request.
    release.set()
    idle(qtbot, window)
    assert not accepted and not window.isVisible()


@pytest.mark.parametrize("cancel_repeat", [False, True], ids=["failure", "cancellation"])
def test_repeat_analysis_keeps_last_result_on_failure_or_cancel(
    window, qtbot, assets, monkeypatch, cancel_repeat
):
    window.accept_demo(assets)
    qtbot.mouseClick(window.analyze_button, Qt.MouseButton.LeftButton)
    idle(qtbot, window)
    original = window.report
    assert original is not None and not window.repository.list_reports()
    findings = window.findings.toPlainText()
    started, release = Event(), Event()
    errors = []

    def fail_repeat(assets, regions, cancel):
        started.set()
        if not release.wait(5):
            raise ValueError("Synthetic test did not release the worker")
        raise ValueError("Synthetic analysis failure")

    monkeypatch.setattr("euroid_forensics.ui.main_window.analyze", fail_repeat)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    qtbot.mouseClick(window.analyze_button, Qt.MouseButton.LeftButton)
    try:
        qtbot.waitUntil(started.is_set)
        assert not window.save_button.isEnabled()
        if cancel_repeat:
            qtbot.mouseClick(window.cancel_button, Qt.MouseButton.LeftButton)
    finally:
        release.set()
    idle(qtbot, window)
    assert window.report is original
    assert window.findings.toPlainText() == findings
    assert "Previous result kept" in window.statusBar().currentMessage()
    assert window.save_button.isEnabled()
    assert errors == ([] if cancel_repeat else ["Synthetic analysis failure"])
    window.views["front"].set_region(Region(140, 110, 300, 300))
    assert window.report is None and not window.save_button.isEnabled()


def test_small_roi_drag_clears_prior_selection(window, qtbot, assets):
    window.accept_demo(assets)
    view = window.views["front"]
    window.region_button.setChecked(True)
    window.toggle_selection()
    view.set_region(Region(100, 100, 100, 100))
    position = view.mapFromScene(300, 300)
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=position)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=position + QPoint(2, 2))
    assert view.region is None


def test_saved_history_handles_malformed_snapshot_without_qt_exception(window):
    import sqlite3

    from PySide6.QtWidgets import QTextBrowser

    window.repository.list_reports()
    with sqlite3.connect(window.repository.path) as connection:
        connection.execute(
            "INSERT INTO reports VALUES (?, ?, ?)",
            (
                "93b37b50-136a-47a4-a045-54660c3798e0",
                "2026-11-03T00:00:00+00:00",
                "[]",
            ),
        )

    def inspect_error():
        dialog = QApplication.activeModalWidget()
        assert "could not be read" in dialog.findChild(QTextBrowser).toPlainText()
        dialog.accept()

    QTimer.singleShot(50, inspect_error)
    window.show_history()


def test_viewer_bgr_buffer_has_correct_colors_and_owns_pixmap(window, assets):
    import gc
    from dataclasses import replace

    import numpy as np

    pixels = np.full((60, 90, 3), (7, 50, 190), np.uint8)
    pixels.setflags(write=False)
    window.accept_asset("front", replace(assets["front"], bgr=pixels))
    window.assets.clear()
    window.views["front"].asset = None
    del pixels
    gc.collect()
    pixmap_item = window.views["front"].scene().items()[0]
    assert pixmap_item.pixmap().toImage().pixelColor(30, 30).getRgb() == (190, 50, 7, 255)


def test_restart_confirm_cancel_failure_and_success(window, monkeypatch):
    calls = []
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    monkeypatch.setattr(window, "_launch_restart", lambda: calls.append("launch") or False)
    window.restart_button.click()
    assert not calls and window.isVisible()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    window.restart_button.click()
    assert calls == ["launch"]
    assert warnings and window.isVisible() and window.restart_button.isEnabled()
    monkeypatch.setattr(window, "_launch_restart", lambda: calls.append("success") or True)
    window.restart_button.click()
    assert calls[-1] == "success" and not window.isVisible()


def test_restart_preserves_current_theme_and_database(window, monkeypatch):
    from euroid_forensics.ui import main_window

    launches = []

    class Process:
        @staticmethod
        def startDetached(program, args, cwd):
            launches.append((program, args, cwd))
            return True, 42

    monkeypatch.setattr(main_window, "QProcess", Process)
    window.theme.setCurrentText("Light")
    assert window._launch_restart()
    program, args, cwd = launches[0]
    assert program == main_window.sys.executable
    assert args == [
        "-m",
        "euroid_forensics",
        "--theme",
        "light",
        "--db",
        str(window.repository.path.resolve()),
    ]
    assert cwd == str(main_window.Path.cwd())


def test_restart_unavailable_during_work(window, qtbot, monkeypatch):
    started, release = Event(), Event()

    def job(cancel):
        started.set()
        release.wait(5)
        return None

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args: pytest.fail("Restart must not prompt during processing"),
    )
    window.start_worker(job, lambda result: None, "Testing restart guard")
    try:
        qtbot.waitUntil(started.is_set)
        assert not window.restart_button.isEnabled()
        window.restart_application()
    finally:
        release.set()
    idle(qtbot, window)
    assert window.restart_button.isEnabled()
