import hashlib
import io

from PIL import Image
from PySide6.QtCore import Qt

from euroid_forensics.storage.case_repository import CaseRepository
from euroid_forensics.ui.ktp_admin import CaseReviewDialog
from euroid_forensics.ui.ktp_intake import KtpIntakeDialog
from euroid_forensics.ui.main_window import MainWindow


def assert_resize(qtbot, window, area, control):
    qtbot.addWidget(window)
    window.show()
    for width, height in ((640, 460), (980, 680), (500, 380)):
        window.resize(width, height)
        qtbot.waitUntil(lambda: window.width() == width and window.height() == height)
        area.ensureWidgetVisible(control)
        qtbot.waitUntil(lambda: control.isVisible())
        assert area.widget().isAncestorOf(control)
        assert (
            area.viewport()
            .rect()
            .intersects(
                control.rect().translated(control.mapTo(area.viewport(), control.rect().topLeft()))
            )
        )


def test_main_window_can_shrink_and_expand(qtbot, tmp_path):
    window = MainWindow(tmp_path / "results.sqlite3")
    window.show_review()
    assert_resize(qtbot, window, window.review_workspace, window.history_button)


def test_intake_and_admin_windows_resize_with_accessible_actions(qtbot, tmp_path):
    repo = CaseRepository(tmp_path / "cases.sqlite3")
    intake = KtpIntakeDialog(repo)
    assert intake.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    qtbot.addWidget(intake)
    intake.show()
    intake.country.setCurrentIndex(1)
    intake.document.setCurrentIndex(1)
    intake.next.click()
    assert intake.pages.currentIndex() == 1
    for width, height in ((1160, 760), (640, 460), (980, 680), (500, 380)):
        intake.resize(width, height)
        qtbot.waitUntil(lambda: intake.width() == width and intake.height() == height)
        for control in (intake.back, intake.next):
            assert control.isVisible()
            assert intake.rect().contains(
                control.rect().translated(control.mapTo(intake, control.rect().topLeft()))
            )
        assert intake.message.isHidden()
        if width >= 980 and height >= 680:
            assert intake.pages.currentWidget().verticalScrollBar().maximum() == 0
    buffer = io.BytesIO()
    Image.new("RGB", (964, 1280), "white").save(buffer, format="JPEG")
    data = buffer.getvalue()
    values = {
        "nik": "0000000000000000",
        "name": "TEST",
        "birth_place": "Test City",
        "birth_date": "01-01-2000",
        "gender": "Perempuan",
        "address": "Synthetic Lane",
        "province": "Test Province",
        "city": "Test City",
        "district": "Test District",
        "village": "Test Village",
        "rt": "001",
        "rw": "002",
    }
    repo.submit("resize-test", values, {}, data, hashlib.sha256(data).hexdigest())
    review = CaseReviewDialog(repo, "resize-test")
    qtbot.addWidget(review)
    review.show()
    qtbot.waitUntil(lambda: review.worker is None)
    assert review.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    review.tabs.setCurrentWidget(review.model_tab)
    review.ocr_progress.begin()
    for width, height in ((1535, 840), (980, 680), (640, 460), (500, 380)):
        review.resize(width, height)
        qtbot.waitUntil(lambda: review.width() == width and review.height() == height)
        for tab in (review.tabs.widget(0), review.ocr_tab, review.file_tab, review.model_tab):
            review.tabs.setCurrentWidget(tab)
            qtbot.wait(20)
            for control in (
                review.save,
                review.reason,
                review.actions,
                review.return_button,
                review.ocr_progress,
            ):
                assert control.isVisible()
                assert review.rect().contains(
                    control.rect().translated(control.mapTo(review, control.rect().topLeft()))
                )
            if width >= 980:
                assert tab.verticalScrollBar().maximum() == 0
                assert tab.horizontalScrollBar().maximum() == 0
        if width == 1535:
            view = review.forensics_view
            assert view.viewer.height() >= 400
            assert (
                view.viewer.mapTo(review, view.viewer.rect().topLeft()).x()
                < view.comparison_note.mapTo(review, view.comparison_note.rect().topLeft()).x()
            )
        review.tabs.setCurrentIndex(0)
        qtbot.wait(20)
        assert review.rect().contains(
            review.preview_ocr.rect().translated(
                review.preview_ocr.mapTo(review, review.preview_ocr.rect().topLeft())
            )
        )
    review.ocr_progress.finish()
