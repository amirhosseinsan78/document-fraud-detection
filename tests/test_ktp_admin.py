import hashlib
import io
import sqlite3
from contextlib import closing

import pytest
from PIL import Image
from PySide6.QtCore import Qt, QTimer

from euroid_forensics.storage.case_repository import (
    APPROVED,
    PHOTO_REQUESTED,
    REJECTED,
    CaseRepository,
)
from euroid_forensics.ui.ktp_admin import CaseReviewDialog
from euroid_forensics.ui.ktp_intake import KtpIntakeDialog


@pytest.mark.parametrize("decision", [APPROVED, REJECTED, PHOTO_REQUESTED])
def test_review_legacy_case_shows_photo_and_form_and_persists_decision(
    qtbot, tmp_path, decision, monkeypatch
):
    path = tmp_path / "cases.sqlite3"
    repo = CaseRepository(path)
    photo = io.BytesIO()
    Image.new("RGB", (180, 100), "blue").save(photo, format="JPEG")
    image = photo.getvalue()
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
    repo.submit("legacy-case", values, {}, image, hashlib.sha256(image).hexdigest())
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TABLE ktp_decisions")
        conn.execute("PRAGMA user_version = 1")

    dialog = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.card.asset is not None)
    assert dialog.card.asset.width == 180
    assert [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())] == [
        "Document Preview",
        "OCR Comparison",
        "File checks",
        "AI model results",
    ]
    assert dialog.form.columnCount() == 6
    assert dialog.form.horizontalHeaderItem(4).text() == "OCR Confidence"
    assert dialog.form.horizontalHeaderItem(5).text() == "Field score"
    dialog.tabs.setCurrentWidget(dialog.file_tab)
    assert dialog.forensics_button.isVisible()
    assert not dialog.model_button.isVisible()
    qtbot.mouseClick(dialog.forensics_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.forensics_table.rowCount() > 0)
    assert "Inconclusive" in dialog.file_note.text()
    assert dialog.forensics_table.item(0, 1).text() == "Consistent"
    assert not dialog.forensics_table.findItems(
        "Learned tamper localization", Qt.MatchFlag.MatchExactly
    )
    assert dialog.forensics_table.item(dialog.forensics_table.rowCount() - 1, 1).text() == "Not run"
    assert repo.load_review("legacy-case").image == image
    assert not dialog.ocr_button.isVisible()
    assert not dialog.result_source.isVisible()
    monkeypatch.setattr("euroid_forensics.fraud_detection.model_runner._config", lambda _: None)
    dialog.tabs.setCurrentWidget(dialog.model_tab)
    assert dialog.model_button.isVisible()
    assert not dialog.forensics_button.isVisible()
    qtbot.mouseClick(dialog.model_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.model_table.rowCount() == 2)
    assert dialog.model_table.item(0, 1).text() == "Not configured"
    assert "0 of 2 models executed" in dialog.model_note.text()
    assert dialog.forensics_table.item(0, 1).text() == "Consistent"
    saved = repo.load_review("legacy-case").forensics
    assert saved["file"]["checks"][0][1] == "Consistent"
    assert len(saved["models"]["results"]) == 2
    reopened = CaseReviewDialog(repo, "legacy-case")
    qtbot.addWidget(reopened)
    qtbot.waitUntil(lambda: reopened.worker is None)
    assert reopened.model_table.rowCount() == 2
    assert "Saved summary" in reopened.model_note.text()
    assert "Saved report" in reopened.file_note.text()
    assert reopened.tabs.currentIndex() == 0
    assert reopened.forensics_view.model.count() == 2
    assert not reopened.forensics_view.mode.isEnabled()
    reopened.close()
    dialog.tabs.setCurrentWidget(dialog.ocr_tab)
    assert dialog.form.isVisible()
    assert dialog.ocr_button.isVisible()
    assert not dialog.model_button.isVisible()
    assert dialog.form.item(0, 1).text() == values["nik"]
    assert dialog.form.item(1, 1).text() == values["name"]
    dialog.actions.setCurrentIndex(dialog.actions.findData(decision))
    if decision != APPROVED:
        qtbot.mouseClick(dialog.save, Qt.MouseButton.LeftButton)
        assert "reason" in dialog.message.text()
        assert len(repo.list_pending()) == 1

    dialog.reason.setText("Synthetic review reason")
    qtbot.mouseClick(dialog.save, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and decision in dialog.case_header.text())
    assert not dialog.save.isEnabled()
    result = CaseRepository(path).load_review("legacy-case")
    assert result.image == image
    assert result.status == decision
    assert result.reason == "Synthetic review reason"
    assert result.decided_at
    assert not repo.list_pending()
    with pytest.raises(ValueError, match="no longer pending"):
        repo.record_decision("legacy-case", APPROVED, "")

    queue = KtpIntakeDialog(repo)
    qtbot.addWidget(queue)
    queue.show()
    queue.tabs.setCurrentIndex(1)
    assert queue.queue.item(0, 0).text() == "legacy-case"
    assert queue.queue.item(0, 3).text() == decision

    details_from_queue = []
    timer = QTimer(queue)

    def inspect_open_case():
        reopened = queue.findChild(CaseReviewDialog)
        if reopened is not None and reopened.worker is None:
            details_from_queue.append(
                (reopened.case_id, reopened.details.text(), reopened.save.isEnabled())
            )
            reopened.reject()

    timer.timeout.connect(inspect_open_case)
    timer.start(20)
    row = queue.queue.visualItemRect(queue.queue.item(0, 0))
    qtbot.mouseClick(queue.queue.viewport(), Qt.MouseButton.LeftButton, pos=row.center())
    timer.stop()
    assert len(details_from_queue) == 1
    case_id, details, can_save = details_from_queue[0]
    assert case_id == "legacy-case"
    assert "Synthetic review reason" in details
    assert not can_save
