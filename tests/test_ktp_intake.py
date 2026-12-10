import json
import sqlite3
from contextlib import closing

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from euroid_forensics.ocr.ktp import MISMATCH, OCR_ONLY, UNCERTAIN, compare_fields
from euroid_forensics.storage.case_repository import PENDING, CaseRepository, SubmissionReceipt
from euroid_forensics.ui.ktp_intake import KtpIntakeDialog


def test_receipt_warns_about_unresolved_fields_even_when_ocr_has_a_note(qtbot, tmp_path):
    dialog = KtpIntakeDialog(CaseRepository(tmp_path / "cases.sqlite3"))
    qtbot.addWidget(dialog)

    def show_receipt(status):
        report = {"note": "OCR completed", "fields": {"occupation": {"status": status}}}
        dialog._show_receipt(SubmissionReceipt("synthetic", PENDING, 1, report))

    show_receipt(OCR_ONLY)
    assert "admin will review" not in dialog.receipt.text()
    for status in (UNCERTAIN, MISMATCH):
        show_receipt(status)
        assert "admin will review" in dialog.receipt.text()


def test_ktp_submits_one_photo_to_persistent_queue(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "cases.sqlite3"
    repository = CaseRepository(path)
    fields = {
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
        "occupation": "TEST WORK",
    }
    readings = {key: [(value, 99)] for key, value in fields.items()}
    calls = []

    def mock_scan(data, empty_fields, *, use_rapid, progress):
        assert use_rapid
        progress(20, "Preparing")
        progress(75, "Recognizing")
        assert all(entry["value"] is None for entry in empty_fields.values())
        calls.append(data)
        return compare_fields(empty_fields, readings, engine="Synthetic OCR")

    monkeypatch.setattr("euroid_forensics.ui.ktp_intake.assess_saved_card", mock_scan)
    dialog = KtpIntakeDialog(repository)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.country.setCurrentIndex(1)
    dialog.document.setCurrentIndex(1)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert dialog.pages.currentIndex() == 1
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert "photo" in dialog.message.text()

    photo = tmp_path / "synthetic.png"
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not an image")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(corrupt), ""))
    qtbot.mouseClick(dialog.choose, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and "corrupt" in dialog.message.text())
    assert dialog.attachment is None

    Image.new("RGB", (200, 128), "blue").save(photo)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(photo), ""))
    qtbot.mouseClick(dialog.choose, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.attachment is not None)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert "confirm" in dialog.message.text()
    dialog.confirm_side.setChecked(True)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.pages.currentIndex() == 2)
    assert calls == [photo.read_bytes()]
    assert dialog.ocr_progress.isHidden()
    assert dialog.ocr_progress.bar.value() == 100
    assert dialog.inputs["address"].text() == "Synthetic Lane"
    assert dialog.field_photo.asset.sha256 == dialog.attachment[1]
    assert dialog.field_splitter.widget(1) is dialog.field_scroll
    assert dialog.field_hints["name"].text() == "Read"
    before = dialog.field_photo.transform().m11()
    dialog.field_photo.zoom(1.25)
    assert dialog.field_photo.transform().m11() > before
    assert not repository.list_cases()
    # Back/forward with same photo preserves edits and avoids a second OCR.
    dialog.inputs["address"].setText("Corrected Lane")
    original_attachment = dialog.attachment
    original_extraction = dialog.extraction
    qtbot.mouseClick(dialog.back, Qt.MouseButton.LeftButton)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(corrupt), ""))
    qtbot.mouseClick(dialog.choose, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and "corrupt" in dialog.message.text())
    assert dialog.attachment == original_attachment
    assert dialog.extraction is original_extraction
    assert dialog.preview.asset.sha256 == original_attachment[1]
    assert dialog.confirm_side.isChecked()
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert dialog.inputs["address"].text() == "Corrected Lane"
    assert len(calls) == 1
    dialog.inputs["occupation"].clear()
    dialog.address_options["rw"].setCurrentText("Not printed")
    dialog.address_options["birth_place"].setCurrentText("Unreadable")
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert dialog.pages.currentIndex() == 3
    assert dialog.review_table.rowCount() == 20
    assert dialog.review_table.item(5, 1).text() == "Corrected Lane"
    assert dialog.review_table.item(5, 2).text() == "Edited / marked"
    assert dialog.review_photo.asset.sha256 == dialog.attachment[1]
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert "Confirm" in dialog.message.text()
    assert not repository.list_cases()
    dialog.confirm_fields.setChecked(True)
    submit = repository.submit

    def database_unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("database locked")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "submit", database_unavailable)
        qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: dialog.worker is None and "retry" in dialog.message.text())
        assert dialog.pages.currentIndex() == 3

    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.pages.currentIndex() == 4)
    assert dialog.case_id in dialog.receipt.text()
    assert len(calls) == 1
    dialog.tabs.setCurrentIndex(1)
    assert dialog.queue.item(0, 0).text() == dialog.case_id
    assert dialog.queue.item(0, 3).text() == "Pending review"
    assert len(CaseRepository(path).list_pending()) == 1
    saved = repository.load_review(dialog.case_id)
    assert saved.ocr["workflow"] == "ocr_first_user_confirmed"
    assert saved.ocr["source_image_sha256"] == saved.image_sha256
    checks = saved.ocr["fields"]
    assert checks["address"]["value"] == "Synthetic Lane"
    assert checks["address"]["status"] == MISMATCH
    assert checks["address"]["initial_suggestion"] == "Synthetic Lane"
    assert checks["address"]["user_changed"]
    assert checks["occupation"]["value"] == "TEST WORK"
    assert checks["occupation"]["user_changed"]
    assert checks["birth_place"]["status"] == UNCERTAIN
    assert saved.fields["birth_place"]["state"] == "Unreadable"
    assert saved.fields["occupation"]["value"] is None
    with closing(sqlite3.connect(path)) as connection:
        form, image, sha = connection.execute(
            "SELECT form_json, image, image_sha256 FROM ktp_cases"
        ).fetchone()
    assert image == photo.read_bytes()
    assert json.loads(form)["fields"]["rt"]["value"] == "001"
    values, states = dialog._values()
    assert submit(dialog.case_id, values, states, image, sha) == dialog.case_id
    assert len(repository.list_pending()) == 1


def test_replacing_photo_requires_new_extraction(qtbot, tmp_path, monkeypatch):
    from euroid_forensics.image_processing.loading import decode_image

    repo = CaseRepository(tmp_path / "cases.sqlite3")
    dialog = KtpIntakeDialog(repo)
    qtbot.addWidget(dialog)
    dialog.show()
    calls = []

    def scan(data, empty_fields, *, use_rapid, progress):
        calls.append(data)
        progress(55, "Primary OCR finished")
        readings = {"name": [("FIRST" if len(calls) == 1 else "SECOND", 99)]}
        return compare_fields(empty_fields, readings, engine="Synthetic OCR")

    monkeypatch.setattr("euroid_forensics.ui.ktp_intake.assess_saved_card", scan)
    dialog.country.setCurrentIndex(1)
    dialog.document.setCurrentIndex(1)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    for i, color in enumerate(("white", "blue")):
        photo = tmp_path / f"photo{i}.png"
        Image.new("RGB", (200, 128), color).save(photo)
        data = photo.read_bytes()
        dialog._show_photo((data, decode_image(data, photo.name)))
        assert dialog.extraction is None
        dialog.confirm_side.setChecked(True)
        qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: dialog.worker is None and dialog.pages.currentIndex() == 2)
        assert dialog.inputs["name"].text() == ("FIRST" if i == 0 else "SECOND")
        assert dialog.scan_sha == dialog.attachment[1]
        assert not repo.list_cases()
        if i == 0:
            dialog.inputs["name"].setText("EDITED")
            qtbot.mouseClick(dialog.back, Qt.MouseButton.LeftButton)
    assert len(calls) == 2
    assert calls[0] != calls[1]


def test_review_layout_has_compact_controls_and_readable_status(qtbot, tmp_path):
    from PySide6.QtWidgets import QPushButton

    dialog = KtpIntakeDialog(CaseRepository(tmp_path / "review.sqlite3"))
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._show_step(3)
    for viewer in (dialog.field_photo, dialog.review_photo):
        controls = viewer.parentWidget().findChildren(QPushButton, "previewControl")
        assert len(controls) == 3
        assert [button.width() for button in controls] == [30, 46, 30]
        assert all(button.height() == 28 for button in controls)
    assert dialog.confirm_fields.objectName() == "intakeConfirm"
    assert dialog.confirm_side.objectName() == "intakeConfirm"
    dialog.confirm_fields.click()
    assert dialog.confirm_fields.isChecked()
    for width, height in ((1160, 760), (980, 680), (640, 460)):
        dialog.resize(width, height)
        qtbot.wait(20)
        assert dialog.review_table.columnWidth(2) == 172
        assert dialog.next.isVisible()
        if width >= 980:
            assert dialog.review_table.horizontalScrollBar().maximum() == 0


def test_queue_opens_keyboard_selected_case_with_enter(qtbot, tmp_path, monkeypatch):
    class CaseDialogStub:
        def __init__(self, repository, case_id, parent):
            opened.append(case_id)

        def exec(self):
            pass

        def deleteLater(self):
            pass

    opened = []
    repository = CaseRepository(tmp_path / "cases.sqlite3")
    monkeypatch.setattr(
        repository,
        "list_cases",
        lambda: [
            ("synthetic-a", "2026-01-01", "KTP", PENDING),
            ("synthetic-b", "2026-01-01", "KTP", PENDING),
        ],
    )
    monkeypatch.setattr("euroid_forensics.ui.ktp_intake.CaseReviewDialog", CaseDialogStub)
    dialog = KtpIntakeDialog(repository)
    qtbot.addWidget(dialog)
    dialog.tabs.setCurrentIndex(1)
    dialog.show()
    dialog.queue.setFocus()
    qtbot.waitUntil(dialog.queue.hasFocus)

    for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        dialog.queue.setCurrentCell(0, 0)
        qtbot.keyClick(dialog.queue, Qt.Key.Key_Down)
        assert dialog.queue.currentRow() == 1
        qtbot.keyClick(dialog.queue, key)
        assert opened == ["synthetic-b"]
        opened.clear()

def test_replacing_a_photo_requires_confirmation_again(qtbot, tmp_path, monkeypatch):
    dialog = KtpIntakeDialog(CaseRepository(tmp_path / "cases.sqlite3"))
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.country.setCurrentIndex(1)
    dialog.document.setCurrentIndex(1)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)

    first = tmp_path / "first.png"
    replacement = tmp_path / "replacement.png"
    Image.new("RGB", (200, 128), "blue").save(first)
    Image.new("RGB", (200, 128), "green").save(replacement)
    selection = iter([first, replacement])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(next(selection)), ""))

    qtbot.mouseClick(dialog.choose, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert dialog.attachment[0] == first.read_bytes()
    dialog.confirm_side.setChecked(True)

    qtbot.mouseClick(dialog.choose, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert dialog.attachment[0] == replacement.read_bytes()
    assert dialog.preview.asset.sha256 == dialog.attachment[1]
    assert not dialog.confirm_side.isChecked()
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert "confirm" in dialog.message.text()
