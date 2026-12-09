from dataclasses import replace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from euroid_forensics.document_validation.profiles import KTP_PROFILE
from euroid_forensics.ui.home_page import HomePage
from euroid_forensics.ui.ktp_intake import KtpIntakeDialog
from euroid_forensics.ui.main_window import MainWindow


def test_startup_home_routes_to_photo_without_reselecting(qtbot, tmp_path):
    window = MainWindow(tmp_path / "reports.sqlite3")
    qtbot.addWidget(window)
    window.show()
    assert window.pages.currentWidget() is window.home_workspace
    assert window.home.country_list.count() == 1
    assert window.home.country_list.currentItem().text() == "Indonesia"
    assert window.home.document_list.count() == 1
    assert window.home.continue_button.isEnabled()
    inspected = []

    def inspect():
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, KtpIntakeDialog)
            assert dialog.pages.currentIndex() == 1
            assert dialog.country.currentIndex() == 1
            assert dialog.document.currentIndex() == 1
            inspected.append(True)
        finally:
            if dialog is not None:
                dialog.reject()

    QTimer.singleShot(100, inspect)
    qtbot.mouseClick(window.home.continue_button, Qt.MouseButton.LeftButton)
    assert inspected
    assert window.pages.currentWidget() is window.home_workspace


def test_profiles_filter_by_country_and_require_document(qtbot):
    second = replace(KTP_PROFILE, country="TST", country_label="Test", scope="test")
    third = replace(second, scope="test-other", document_label="Test other document")
    page = HomePage((KTP_PROFILE, second, third))
    qtbot.addWidget(page)
    assert page.country_list.count() == 2
    page.country_list.setCurrentRow(1)
    assert page.document_list.count() == 2
    assert not page.continue_button.isEnabled()
    page.document_list.setCurrentRow(1)
    with qtbot.waitSignal(page.profile_selected) as signal:
        page.continue_button.click()
    assert signal.args == [(third.scope, third.revision)]
    page.country_list.setCurrentRow(0)
    assert page.document_list.count() == 1
    assert page.continue_button.isEnabled()


def test_home_tools_and_resize(qtbot, tmp_path):
    window = MainWindow(tmp_path / "reports.sqlite3")
    qtbot.addWidget(window)
    window.show()
    for width, height in ((1420, 900), (640, 460), (500, 380)):
        window.resize(width, height)
        window.home_workspace.ensureWidgetVisible(window.home.continue_button)
        assert window.home.continue_button.isVisible()
    actions = {action.text(): action for action in window.home.tools_menu.actions()}
    assert {"Admin queue", "Dataset Lab", "Saved results", "Appearance"} <= actions.keys()
    actions["Preliminary image review"].trigger()
    assert window.pages.currentWidget() is window.review_workspace
    window.home_button.click()
    assert window.pages.currentWidget() is window.home_workspace
